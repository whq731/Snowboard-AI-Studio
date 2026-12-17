"""OSV 原生渲染适配器（osvcut）：直接从 .OSV 渲染指定时间段 + 取景的竖屏 MP4，不依赖 DJI Studio。

依赖：本机克隆的 osvcut（默认 ``out/research/osvcut``，可用环境变量 ``OSVCUT_DIR`` 指定）
及其运行环境（CUDA 版 PyTorch、opencv、ffmpeg 含 nvenc）。实测与说明见
``docs/OSV_OPENSOURCE_EVAL.md``。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from .errors import RenderError


def default_python() -> str:
    """osvcut 运行解释器：环境变量 OSVCUT_PYTHON > 仓库 .venv > 当前解释器。"""
    env = os.environ.get("OSVCUT_PYTHON")
    if env:
        return env
    repo = Path(__file__).resolve().parents[1]
    for c in (repo / ".venv" / "Scripts" / "python.exe", repo / ".venv" / "bin" / "python"):
        if c.exists():
            return str(c)
    return sys.executable


def find_osvcut(root: Optional[str | Path] = None) -> Optional[Path]:
    cands: list[Path] = []
    if root:
        cands.append(Path(root))
    env = os.environ.get("OSVCUT_DIR")
    if env:
        cands.append(Path(env))
    repo = Path(__file__).resolve().parents[1]
    cands += [repo / "out" / "research" / "osvcut", repo / "tools" / "osvcut"]
    for c in cands:
        if (c / "osvcut.py").exists():
            return c
    return None


def build_spec(
    osv_path: str | Path,
    in_s: float,
    out_s: float,
    dst: str | Path,
    *,
    size: tuple[int, int] = (1080, 1920),
    fps: int = 30,
    yaw: float = 0.0,
    pitch: float = 0.0,
    fov: float = 90.0,
    keys: Optional[list[dict[str, Any]]] = None,
    stabilize: str = "level",
    seam: str = "flow",
    extra: Optional[dict[str, Any]] = None,
) -> dict:
    """构造 osvcut spec。

    ``keys`` 为多关键帧取景（[{"t": 片段内相对秒, "yaw", "pitch", "fov"}, ...]）；
    给出时忽略 yaw/pitch（fov 作为缺省值）。
    """
    if out_s <= in_s:
        raise RenderError(f"无效 OSV 区间：{in_s} → {out_s}")
    if keys:
        ks = []
        for k in keys:
            if not isinstance(k, dict):
                raise RenderError("view.keys 的每一项必须是对象")
            try:
                ks.append({
                    "t": round(float(k.get("t", 0.0)), 3),
                    "yaw": float(k.get("yaw", 0.0)),
                    "pitch": float(k.get("pitch", 0.0)),
                    "fov": float(k.get("fov", fov)),
                })
            except (TypeError, ValueError) as exc:
                raise RenderError(f"view.keys 含非数字字段：{k!r}") from exc
        ks.sort(key=lambda x: x["t"])
        spec_keys = ks
    else:
        spec_keys = [{"t": 0, "yaw": float(yaw), "pitch": float(pitch), "fov": float(fov)}]
    spec: dict[str, Any] = {
        "src": str(Path(osv_path).resolve()).replace("\\", "/"),
        "in": round(float(in_s), 3),
        "out": round(float(out_s), 3),
        "proj": "flat",
        "size": [int(size[0]), int(size[1])],
        "fps": int(fps),
        "seam": seam,
        "stabilize": stabilize,
        "keys": spec_keys,
        "dst": str(Path(dst).resolve()).replace("\\", "/"),
    }
    if extra:
        spec.update(extra)
    return spec


def auto_view(
    osv_path: str | Path,
    in_s: float,
    out_s: float,
    *,
    fov: float = 100.0,
    target_x: float = 0.72,
    target_y: float = 0.53,
    size: tuple[int, int] = (1080, 1920),
    sample_dt: float = 0.5,
    smooth: int = 3,
    min_area_frac: float = 0.01,
    python_exe: Optional[str] = None,
    osvcut_root: Optional[str | Path] = None,
    weights: Optional[str | Path] = None,
    timeout: float = 900.0,
    cache_dir: Optional[str | Path] = None,
) -> dict[str, Any]:
    """自动取景：YOLO 找到骑手 → 生成 osvcut 多关键帧 keys（含目标位置偏移）。

    需要仓库 .venv（torch/ultralytics/opencv）与 osvcut；结果按输入指纹缓存在
    ``data/cache/framing/``（可用 ``cache_dir`` 覆盖，传 False 禁用缓存）。
    """
    import hashlib

    src = Path(osv_path)
    if not src.exists():
        raise RenderError(f"OSV 文件不存在：{src}")
    if out_s <= in_s:
        raise RenderError(f"无效 OSV 区间：{in_s} → {out_s}")
    repo = Path(__file__).resolve().parents[1]
    script = repo / "tools" / "auto_frame.py"
    if not script.exists():
        raise RenderError(f"找不到自动取景脚本：{script}")
    root = find_osvcut(osvcut_root)
    if root is None:
        raise RenderError("找不到 osvcut（自动取景需要它解码全景帧）")
    st = src.stat()
    wpath = Path(weights) if weights else repo / "models" / "yolo11n.pt"
    wkey = (wpath.name, wpath.stat().st_size if wpath.exists() else 0)
    key_src = json.dumps({
        "v": 1, "path": str(src.resolve()), "size": st.st_size, "mtime": int(st.st_mtime),
        "in": round(float(in_s), 3), "out": round(float(out_s), 3), "fov": fov,
        "tx": target_x, "ty": target_y, "size": list(size), "dt": sample_dt,
        "smooth": smooth, "min_area": min_area_frac, "weights": wkey,
        "script_mtime": int(script.stat().st_mtime), "osvcut": str(root.resolve()),
    }, sort_keys=True)
    key = hashlib.sha1(key_src.encode("utf-8")).hexdigest()
    cdir: Optional[Path]
    if cache_dir is False or cache_dir == "":
        cdir = None
    else:
        cdir = Path(cache_dir) if cache_dir else repo / "data" / "cache" / "framing"
    if cdir is not None:
        cp = cdir / f"{key}.json"
        if cp.exists():
            try:
                return json.loads(cp.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
    py = python_exe or default_python()
    tmp_out = (cdir / f"{key}.tmp.json") if cdir is not None else (Path(os.environ.get("TEMP", ".")) / f"auto_frame_{key}.json")
    if cdir is not None:
        cdir.mkdir(parents=True, exist_ok=True)
    cmd = [
        py, str(script), str(src.resolve()), f"{float(in_s):.3f}", f"{float(out_s):.3f}", str(tmp_out),
        "--fov", f"{fov:g}", "--target-x", f"{target_x:g}", "--target-y", f"{target_y:g}",
        "--size", f"{int(size[0])}x{int(size[1])}", "--sample-dt", f"{sample_dt:g}",
        "--smooth", str(int(smooth)), "--min-area-frac", f"{min_area_frac:g}",
        "--osvcut-dir", str(root), "--weights", str(wpath),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RenderError(f"自动取景超时（{timeout:.0f}s）：{src.name} [{in_s}–{out_s}]") from exc
    except OSError as exc:
        raise RenderError(f"无法启动自动取景：{exc}") from exc
    if proc.returncode != 0 or not tmp_out.exists():
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-800:]
        raise RenderError(f"自动取景失败（returncode={proc.returncode}）：{tail}")
    try:
        res = json.loads(tmp_out.read_text(encoding="utf-8"))
    finally:
        try:
            tmp_out.unlink()
        except OSError:
            pass
    res.pop("samples_detail", None)
    if cdir is not None:
        (cdir / f"{key}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def render_osv_clip(
    osv_path: str | Path,
    in_s: float,
    out_s: float,
    dst: str | Path,
    *,
    size: tuple[int, int] = (1080, 1920),
    fps: int = 30,
    yaw: float = 0.0,
    pitch: float = 0.0,
    fov: float = 90.0,
    keys: Optional[list[dict[str, Any]]] = None,
    stabilize: str = "level",
    seam: str = "flow",
    python_exe: Optional[str] = None,
    osvcut_root: Optional[str | Path] = None,
    timeout: float = 1800.0,
    workdir: Optional[str | Path] = None,
    extra: Optional[dict[str, Any]] = None,
) -> Path:
    """调用 osvcut 把 OSV 的 [in_s, out_s) 渲染为竖屏 MP4。"""
    root = find_osvcut(osvcut_root)
    if root is None:
        raise RenderError(
            "找不到 osvcut：请克隆 https://github.com/ezshrimps/osvcut 到 out/research/osvcut，"
            "或设置环境变量 OSVCUT_DIR 指向它"
        )
    src = Path(osv_path)
    if not src.exists():
        raise RenderError(f"OSV 文件不存在：{src}")
    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    spec = build_spec(src, in_s, out_s, dst_p, size=size, fps=fps, yaw=yaw, pitch=pitch,
                      fov=fov, keys=keys, stabilize=stabilize, seam=seam, extra=extra)
    wd = Path(workdir) if workdir else dst_p.parent
    wd.mkdir(parents=True, exist_ok=True)
    spec_path = wd / (dst_p.stem + ".osvcut.json")
    spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    py = python_exe or default_python()
    cmd = [py, str(root / "osvcut.py"), str(spec_path)]
    try:
        proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True,
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RenderError(f"osvcut 渲染超时（{timeout:.0f}s）：{src.name} [{in_s}–{out_s}]") from exc
    except OSError as exc:
        raise RenderError(f"无法启动 osvcut：{exc}") from exc
    if proc.returncode != 0 or not dst_p.exists():
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-1000:]
        raise RenderError(f"osvcut 渲染失败（returncode={proc.returncode}）：{tail}")
    return dst_p
