"""OSV 自动取景（在仓库 .venv 解释器下运行）。

用 YOLO 人物检测在等距柱状全景里找到离相机最近的人（骑手），把每一帧的位置换算成
osvcut 的 flat 取景角（yaw/pitch，与等距柱状坐标同系：yaw=lon，pitch=lat），平滑后输出
多关键帧 ``keys``；并按 ``--target-x/--target-y`` 把骑手放到画面指定位置（默认偏右，
给左上角 HUD 留出空间）。

用法（由 snowboard.panorama.auto_view 调用）::

    .venv/Scripts/python.exe tools/auto_frame.py <osv> <t0> <t1> <out.json> \
        --fov 100 --target-x 0.62 --target-y 0.54 --sample-dt 0.5

输出 JSON::

    {"keys": [{"t": 0.0, "yaw": -132.1, "pitch": -3.7, "fov": 100.0}, ...],
     "fov": 100.0, "coverage": 1.0, "detected": 20, "samples": 20,
     "size": [1080, 1920], "samples_detail": [...]}
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import torch


def _find_osvcut(explicit: str | None) -> Path:
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit))
    env = os.environ.get("OSVCUT_DIR")
    if env:
        cands.append(Path(env))
    repo = Path(__file__).resolve().parents[1]
    cands += [repo / "out" / "research" / "osvcut", repo / "tools" / "osvcut"]
    for c in cands:
        if (c / "osvcut.py").exists():
            return c
    raise SystemExit("找不到 osvcut 目录：用 --osvcut-dir 或环境变量 OSVCUT_DIR 指定")


def _src_fps(osv: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=r_frame_rate", "-of", "csv=p=0", osv],
        capture_output=True, text=True,
    ).stdout.strip().split("\n")[0]
    try:
        num, den = out.split("/")
        return float(num) / float(den or 1)
    except Exception:
        return 50.0


def _rx(p_deg: float) -> np.ndarray:
    p = math.radians(p_deg)
    return np.array([[1, 0, 0], [0, math.cos(p), -math.sin(p)], [0, math.sin(p), math.cos(p)]])


def _rz(y_deg: float) -> np.ndarray:
    y = math.radians(y_deg)
    return np.array([[math.cos(y), math.sin(y), 0], [-math.sin(y), math.cos(y), 0], [0, 0, 1.0]])


def solve_view(yaw_r: float, pitch_r: float, *, fov: float, target_x: float, target_y: float,
               aspect: float) -> tuple[float, float]:
    """求 osvcut flat 取景的 (yaw, pitch)，使骑手方向 (yaw_r, pitch_r) 落在画面 (target_x, target_y)。

    与 osvcut 一致：世界方向 = M @ Rz(yaw) @ Rx(pitch) @ base，base 中心为 +y，
    aspect = 画面高/宽（竖屏 16/9）。
    """
    f = 0.5 / math.tan(math.radians(fov) / 2)
    xs = (target_x - 0.5) / f
    zs = -(target_y - 0.5) * aspect / f
    bt = np.array([xs, 1.0, zs])
    bt /= np.linalg.norm(bt)
    yr, pr = math.radians(yaw_r), math.radians(pitch_r)
    br = np.array([math.sin(yr) * math.cos(pr), math.cos(yr) * math.cos(pr), math.sin(pr)])
    a, c = bt[1], bt[2]
    R = math.hypot(a, c)
    phi = math.atan2(c, a)
    p = math.asin(max(-1.0, min(1.0, br[2] / R))) - phi
    u = _rx(math.degrees(p)) @ bt
    y = math.degrees(math.atan2(br[0], br[1]) - math.atan2(u[0], u[1]))
    # 归一到 (-180, 180]
    y = (y + 180.0) % 360.0 - 180.0
    return y, math.degrees(p)


def _smooth(vals: list[float], win: int) -> list[float]:
    if win <= 1 or len(vals) < 3:
        return list(vals)
    half = win // 2
    out = []
    for i in range(len(vals)):
        lo, hi = max(0, i - half), min(len(vals), i + half + 1)
        out.append(sum(vals[lo:hi]) / (hi - lo))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="OSV auto framing via YOLO person detection")
    ap.add_argument("osv")
    ap.add_argument("t0", type=float)
    ap.add_argument("t1", type=float)
    ap.add_argument("out_json")
    ap.add_argument("--fov", type=float, default=100.0, help="竖屏 flat 水平视场角（度）")
    ap.add_argument("--size", default="1080x1920", help="目标画布 WxH（决定纵横比）")
    ap.add_argument("--target-x", type=float, default=0.72, help="骑手在画面中的水平位置 (0-1)")
    ap.add_argument("--target-y", type=float, default=0.53, help="骑手在画面中的垂直位置 (0-1)")
    ap.add_argument("--sample-dt", type=float, default=0.5, help="采样间隔（秒）")
    ap.add_argument("--smooth", type=int, default=3, help="关键帧平滑窗口（样本数）")
    ap.add_argument("--conf", type=float, default=0.15)
    ap.add_argument("--min-area-frac", type=float, default=0.01, help="最小人物框面积占比（相对全景帧）")
    ap.add_argument("--eq-width", type=int, default=1440)
    ap.add_argument("--eq-height", type=int, default=720)
    ap.add_argument("--weights", default=None)
    ap.add_argument("--osvcut-dir", default=None)
    args = ap.parse_args(argv)

    t_start = time.time()
    osv = str(Path(args.osv).resolve())
    if not Path(osv).exists():
        raise SystemExit(f"OSV 不存在：{osv}")
    if args.t1 <= args.t0:
        raise SystemExit("t1 必须大于 t0")
    W_can, H_can = (int(x) for x in args.size.lower().split("x"))
    aspect = H_can / W_can

    osvcut_dir = _find_osvcut(args.osvcut_dir)
    sys.path.insert(0, str(osvcut_dir))
    import osvcut as O  # noqa: E402

    repo = Path(__file__).resolve().parents[1]
    weights = args.weights or str(repo / "models" / "yolo11n.pt")
    os.environ.setdefault("YOLO_CONFIG_DIR", str(repo / "models"))
    from ultralytics import YOLO  # noqa: E402

    if not Path(weights).exists():
        try:
            from ultralytics.utils import downloads
            downloads.safe_download(
                "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n.pt",
                file=weights,
            )
        except Exception as exc:  # pragma: no cover - network dependent
            raise SystemExit(f"缺少 YOLO 权重 {weights}，且自动下载失败：{exc}")
    model = YOLO(weights)

    Wo, Ho = int(args.eq_width), int(args.eq_height)
    srcfps = _src_fps(osv)
    step = max(1, round(srcfps * max(0.05, args.sample_dt)))
    cal = O.load_calib(osv)
    W = cal["W"]
    lenses = [O.Lens(cal, L) for L in cal["lenses"]]
    _ts, Ms = O.level_frames(osv, "level", 1.0)
    eq_base = O.view_dirs("equirect", Wo, Ho)
    min_area = float(args.min_area_frac) * Wo * Ho

    samples: list[dict] = []
    reader = O.FrameReader(osv, args.t0, args.t1, step, W)
    try:
        with torch.no_grad():
            k = 0
            for raw in reader:
                t_abs = args.t0 + k * step / srcfps
                if t_abs > args.t1 + 1e-6:
                    break
                im = O.yuv420_to_rgb(raw, W, 2 * W)
                imgs = [im[None, :, :, :W], im[None, :, :, W:]]
                M = Ms[min(int(np.searchsorted(_ts, t_abs)), len(Ms) - 1)]
                d = eq_base @ torch.tensor(M, dtype=torch.float32, device=O.dev).T
                out = 0
                ws = 0
                for L, img in zip(lenses, imgs):
                    c, w = L.sample(img, d)
                    out = out + c * w
                    ws = ws + w
                out = (out / (ws + 1e-6)).clamp(0, 1)
                rgb = (out * 255).byte().permute(1, 2, 0).cpu().numpy()
                bgr = np.ascontiguousarray(rgb[:, :, ::-1])
                rolled = np.roll(bgr, Wo // 2, axis=1)
                r = model.predict(rolled, imgsz=960, conf=args.conf, classes=[0], verbose=False)[0]
                boxes = r.boxes.xyxy.cpu().numpy()
                confs = r.boxes.conf.cpu().numpy()
                rec = {"t": round(t_abs - args.t0, 3), "found": False}
                if len(boxes):
                    areas = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
                    j = int(np.argmax(areas))
                    if float(areas[j]) >= min_area:
                        x1, y1, x2, y2 = boxes[j]
                        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
                        xo = (cx - Wo / 2) % Wo  # np.roll 移位后的原始列
                        lon = ((xo + 0.5) / Wo - 0.5) * 2 * math.pi
                        lat = (0.5 - (cy + 0.5) / Ho) * math.pi
                        rec.update({
                            "found": True,
                            "yaw": round(math.degrees(lon), 2),
                            "pitch": round(math.degrees(lat), 2),
                            "area_frac": round(float(areas[j]) / (Wo * Ho), 4),
                            "conf": round(float(confs[j]), 2),
                        })
                samples.append(rec)
                k += 1
    finally:
        reader.close()

    found = [s for s in samples if s.get("found")]
    result: dict = {
        "fov": float(args.fov), "target_x": args.target_x, "target_y": args.target_y,
        "size": [W_can, H_can], "samples": len(samples), "detected": len(found),
        "coverage": round(len(found) / max(1, len(samples)), 3),
        "keys": [], "samples_detail": samples,
        "elapsed_s": round(time.time() - t_start, 1),
    }
    if not found:
        Path(args.out_json).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: v for k, v in result.items() if k != "samples_detail"}, ensure_ascii=False))
        return 0

    # 缺失样本用相邻检测结果线性插值（yaw 先解卷绕）
    ts = np.array([s["t"] for s in samples], dtype=float)
    ft = np.array([s["t"] for s in found], dtype=float)
    fy = np.array([s["yaw"] for s in found], dtype=float)
    fy = np.degrees(np.unwrap(np.radians(fy)))
    fp = np.array([s["pitch"] for s in found], dtype=float)
    yaw_i = np.interp(ts, ft, fy)
    pitch_i = np.interp(ts, ft, fp)
    yaw_s = _smooth(list(yaw_i), int(args.smooth))
    pitch_s = _smooth(list(pitch_i), int(args.smooth))

    keys = []
    for t, yr, pr in zip(ts, yaw_s, pitch_s):
        vy, vp = solve_view(float(yr), float(pr), fov=args.fov,
                            target_x=args.target_x, target_y=args.target_y, aspect=aspect)
        keys.append({"t": round(float(t), 3), "yaw": round(vy, 2), "pitch": round(vp, 2),
                     "fov": round(float(args.fov), 2)})
    # 结尾补一个关键帧，覆盖最后采样点到片尾
    dur = args.t1 - args.t0
    if keys and keys[-1]["t"] < dur - 1e-3:
        last = dict(keys[-1])
        last["t"] = round(dur, 3)
        keys.append(last)
    result["keys"] = keys
    Path(args.out_json).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k not in ("samples_detail", "keys")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
