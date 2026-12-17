"""关键帧确认图：按 EDL 截取若干静帧并叠加 HUD，用于渲染前快速确认取景/版式。

不渲染完整视频：OSV 素材每帧只调 osvcut 渲染 0.05s（2 帧内取第 1 帧），
MP4 素材用 ffmpeg 直接抽帧；HUD 复用 ``hud.write_hud_ass``，用 setpts 把静帧
移到片段内时间 τ 处套字幕再移回，保证淡入/位置与成片一致。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from . import hud
from .errors import RenderError


def view_at(keys: list[dict], t: float) -> dict:
    """按 osvcut ``interp_kf`` 的规则（默认 smoothstep 缓动、yaw 最短弧）取 t 时刻取景。"""
    ks = sorted(keys, key=lambda k: float(k.get("t", 0.0)))
    if not ks:
        return {"yaw": 0.0, "pitch": 0.0, "fov": 100.0}
    if t <= float(ks[0]["t"]):
        return dict(ks[0])
    for a, b in zip(ks, ks[1:]):
        ta, tb = float(a["t"]), float(b["t"])
        if t <= tb:
            s = (t - ta) / max(1e-9, tb - ta)
            if a.get("ease") != "linear":
                s = s * s * (3 - 2 * s)
            dy = ((float(b["yaw"]) - float(a["yaw"]) + 180) % 360) - 180
            fa = float(a.get("fov", b.get("fov", 100.0)))
            fb = float(b.get("fov", fa))
            return {
                "yaw": float(a["yaw"]) + dy * s,
                "pitch": float(a["pitch"]) + (float(b["pitch"]) - float(a["pitch"])) * s,
                "fov": fa + (fb - fa) * s,
            }
    return dict(ks[-1])


def _run(cmd: list[str], *, cwd: Optional[str] = None) -> None:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-600:]
        raise RenderError(f"命令失败（{cmd[0]}，rc={proc.returncode}）：{tail}")


def _esc_filter_path(p: Path) -> str:
    return str(p.resolve()).replace("\\", "/").replace(":", "\\:")


def _contact_sheet(items: list[dict], out_path: Path, *, cols: int = 3, cell_w: int = 360,
                   cell_h: int = 640) -> Optional[Path]:
    try:
        from PIL import Image, ImageDraw
    except ImportError:  # pragma: no cover
        return None
    if not items:
        return None
    rows = (len(items) + cols - 1) // cols
    band = 34
    sheet = Image.new("RGB", (cols * cell_w, rows * (cell_h + band)), (16, 18, 24))
    draw = ImageDraw.Draw(sheet)
    for idx, it in enumerate(items):
        r, c = divmod(idx, cols)
        x0, y0 = c * cell_w, r * (cell_h + band)
        try:
            im = Image.open(it["file"]).convert("RGB").resize((cell_w, cell_h))
            sheet.paste(im, (x0, y0 + band))
        except OSError:
            continue
        label = (f"r{int(it.get('run_index') or 0):02d} s{int(it.get('segment_index') or 0) + 1}  "
                 f"clip {it.get('t_clip_s', 0):.1f}s  src {it.get('t_source_s', 0):.1f}s")
        draw.text((x0 + 8, y0 + 9), label, fill=(255, 255, 0))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, quality=90) if str(out_path).lower().endswith((".jpg", ".jpeg")) else sheet.save(out_path)
    return out_path


def generate_frames(
    edl: dict,
    out_dir: str | Path,
    *,
    conn=None,
    project_dir: Optional[str | Path] = None,
    source_root: Optional[str | Path] = None,
    times: Optional[list[float]] = None,
    fractions: tuple[float, ...] = (0.2, 0.5, 0.8),
    hud_enabled: bool = True,
    font: Optional[str] = None,
    watermark: Optional[str] = None,
    safe_top: int = 190,
    safe_x: int = 84,
    safe_bottom: int = 430,
    ffmpeg: str = "ffmpeg",
    osv_python: Optional[str] = None,
    osv_seam: str = "flow",
    osv_stabilize: str = "level",
    osv_timeout: float = 600.0,
    make_sheet: bool = True,
) -> dict:
    """按 EDL 生成关键帧 PNG + 对照拼图，返回 {frames, sheet, out_dir, manifest}。"""
    from .edl import validate_edl
    from .render import resolve_clip_source

    errs = validate_edl(edl)
    if errs:
        raise RenderError("EDL 校验失败：" + "；".join(errs))
    canvas = edl["canvas"]
    w, h, fps = int(canvas["width"]), int(canvas["height"]), int(canvas["fps"])
    font_name = font or hud.DEFAULT_FONT
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="sbs_frames_"))
    records: list[dict] = []
    try:
        for i, clip in enumerate(edl.get("clips") or []):
            rate = float(clip.get("playback_rate") or 1.0)
            src_in, src_out = float(clip["source_in_s"]), float(clip["source_out_s"])
            dur = (src_out - src_in) / rate
            clip_ts = [round(float(t), 3) for t in times] if times else \
                [round(f * dur, 3) for f in fractions]
            src_path = resolve_clip_source(clip, conn=conn, source_root=source_root,
                                           project_dir=project_dir)
            is_osv = src_path.suffix.lower() == ".osv"
            ass_path: Optional[Path] = None
            if hud_enabled:
                ass_path = tmp / f"hud_{i:02d}.ass"
                hud.write_hud_ass(
                    clip, ass_path, date=edl.get("date", ""), duration_s=dur, font=font_name,
                    canvas=canvas, watermark=watermark, safe_margin_top=safe_top,
                    safe_margin_x=safe_x, safe_margin_bottom=safe_bottom,
                )
            for k, tau in enumerate(clip_ts):
                if tau < 0 or tau > dur + 1e-6:
                    raise RenderError(f"{clip.get('clip_id')}: 取样时间 {tau}s 超出片段时长 {dur:.2f}s")
                src_t = src_in + tau * rate
                raw_png = tmp / f"raw_{i:02d}_{k:02d}.png"
                view_info: dict = {}
                if is_osv:
                    from . import panorama

                    view = clip.get("view") or {}
                    keys = view.get("keys")
                    if keys:
                        v = view_at(keys, src_t - src_in)
                        view_info = {"yaw": round(v["yaw"], 2), "pitch": round(v["pitch"], 2),
                                     "fov": round(v["fov"], 2), "auto": True}
                    else:
                        v = {"yaw": float(view.get("yaw", 0.0)), "pitch": float(view.get("pitch", 0.0)),
                             "fov": float(view.get("fov", 90.0))}
                        view_info = {"yaw": v["yaw"], "pitch": v["pitch"], "fov": v["fov"], "auto": False}
                    mp4 = tmp / f"osv_{i:02d}_{k:02d}.mp4"
                    panorama.render_osv_clip(
                        src_path, src_t, src_t + 0.06, mp4, size=(w, h), fps=fps,
                        yaw=v["yaw"], pitch=v["pitch"], fov=v["fov"], stabilize=osv_stabilize,
                        seam=osv_seam, python_exe=osv_python, timeout=osv_timeout, workdir=tmp,
                    )
                    _run([ffmpeg, "-v", "error", "-y", "-i", str(mp4), "-frames:v", "1", str(raw_png)])
                else:
                    vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
                    _run([ffmpeg, "-v", "error", "-y", "-ss", f"{src_t:.3f}", "-i", str(src_path),
                          "-frames:v", "1", "-vf", vf, str(raw_png)])
                final_png = out / f"{clip.get('clip_id', f'clip{i:02d}')}_f{tau:.1f}s.png"
                if ass_path is not None:
                    vf = (f"setpts=PTS+{tau}/TB,subtitles='{_esc_filter_path(ass_path)}',"
                          f"setpts=PTS-{tau}/TB")
                    _run([ffmpeg, "-v", "error", "-y", "-i", str(raw_png), "-vf", vf,
                          "-frames:v", "1", str(final_png)])
                else:
                    shutil.copyfile(raw_png, final_png)
                rec = {
                    "clip_id": clip.get("clip_id"),
                    "run_index": clip.get("run_index"),
                    "segment_index": clip.get("segment_index"),
                    "t_clip_s": tau,
                    "t_source_s": round(src_t, 3),
                    "file": str(final_png),
                    "asset_file": clip.get("asset_file"),
                    "view": view_info,
                    "hud": clip.get("hud") or {},
                }
                records.append(rec)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    sheet_path = None
    if make_sheet and records:
        cols = min(3, len(records))
        sheet_path = _contact_sheet(records, out / "sheet.png", cols=cols)
    manifest = {
        "project_date": edl.get("date"), "preset": edl.get("preset"),
        "out_dir": str(out), "frames": records,
        "sheet": (str(sheet_path) if sheet_path else None),
    }
    (out / "frames.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"frames": [r["file"] for r in records], "sheet": (str(sheet_path) if sheet_path else None),
            "out_dir": str(out), "manifest": str(out / "frames.json"), "records": records}
