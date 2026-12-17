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
    stabilize: str = "level",
    seam: str = "flow",
    extra: Optional[dict[str, Any]] = None,
) -> dict:
    if out_s <= in_s:
        raise RenderError(f"无效 OSV 区间：{in_s} → {out_s}")
    spec: dict[str, Any] = {
        "src": str(Path(osv_path).resolve()).replace("\\", "/"),
        "in": round(float(in_s), 3),
        "out": round(float(out_s), 3),
        "proj": "flat",
        "size": [int(size[0]), int(size[1])],
        "fps": int(fps),
        "seam": seam,
        "stabilize": stabilize,
        "keys": [{"t": 0, "yaw": float(yaw), "pitch": float(pitch), "fov": float(fov)}],
        "dst": str(Path(dst).resolve()).replace("\\", "/"),
    }
    if extra:
        spec.update(extra)
    return spec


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
                      fov=fov, stabilize=stabilize, seam=seam, extra=extra)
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
