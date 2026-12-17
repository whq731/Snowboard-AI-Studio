"""素材索引：扫描 OSV / MP4 / MOV / LRF，用 ExifTool + ffprobe 提取元数据并确定开拍时间。

原则（DESIGN.md §3.2 / §6.1）：
- 不修改原始文件；只读索引。
- **绝不把文件系统 mtime/ctime 当作拍摄开始时间**。
- 元数据无时区时不静默假定 UTC/本机时区：要么用带时区的元数据，要么用文件名时间
  并按配置的雪场时区补齐（来源明确写进 ``start_source`` / ``tz_source``）。
- 工具缺失（exiftool / ffprobe）优雅降级，不报错中断。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .timeutil import iso_local, iso_utc, parse_aware, parse_exif_datetime

CAMERA_NAME_RE = re.compile(r"^CAM_(\d{14})_\d{4}_[A-Za-z]", re.IGNORECASE)

VIDEO_SUFFIX_KIND = {".mp4": "mp4", ".mov": "mov", ".osv": "osv", ".lrf": "lrf"}


def find_exiftool() -> Optional[str]:
    for name in ("exiftool", "ExifTool.exe"):
        exe = shutil.which(name)
        if exe:
            return exe
    candidates = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "Programs" / "ExifTool" / "ExifTool.exe")
    candidates.append(Path(r"C:\Program Files\ExifTool\ExifTool.exe"))
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def parse_camera_filename(name: str) -> Optional[datetime]:
    """从 DJI 文件名解析拍摄开始时间（naive，相机本地时间）。"""
    base = re.split(r"[\\/]", str(name))[-1]
    m = CAMERA_NAME_RE.match(base)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def _clean_env() -> dict:
    env = dict(os.environ)
    for k in ("LANG", "LC_ALL", "LANGUAGE"):
        env.pop(k, None)
    return env


def run_ffprobe(path: str | Path, ffprobe: str = "ffprobe", timeout: float = 30.0) -> dict:
    exe = shutil.which(ffprobe) or ffprobe
    try:
        proc = subprocess.run(
            [exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, timeout=timeout, check=False, env=_clean_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if proc.returncode != 0:
        return {}
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


EXIFTOOL_TAGS = [
    "-DateTimeOriginal", "-CreateDate", "-MediaCreateDate", "-TrackCreateDate",
    "-ContentCreateDate", "-CreationDate", "-Duration", "-ImageSize",
]


def run_exiftool(path: str | Path, exiftool: Optional[str] = None, timeout: float = 30.0) -> dict:
    exe = exiftool or find_exiftool()
    if not exe:
        return {}
    try:
        proc = subprocess.run(
            [exe, "-j", "-n", *EXIFTOOL_TAGS, str(path)],
            capture_output=True, text=True, timeout=timeout, check=False, env=_clean_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if proc.returncode != 0:
        return {}
    try:
        data = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        return {}
    if isinstance(data, list) and data and isinstance(data[0], dict):
        out = dict(data[0])
        out.pop("SourceFile", None)
        return out
    return {}


def _parse_ratio(text: Any) -> Optional[float]:
    if not text:
        return None
    s = str(text)
    try:
        if "/" in s:
            a, b = s.split("/", 1)
            b_f = float(b)
            return round(float(a) / b_f, 3) if b_f else None
        return float(s)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _parse_duration_value(value: Any) -> Optional[float]:
    """ExifTool 的 Duration 可能是秒数（-n）或 "0:02:50" 形式。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    try:
        return float(s)
    except ValueError:
        pass
    m = re.match(r"^(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)$", s)
    if m:
        h, mi, sec = int(m.group(1) or 0), int(m.group(2)), float(m.group(3))
        return h * 3600 + mi * 60 + sec
    return None


def _container_info(ffprobe_data: dict) -> dict:
    fmt = ffprobe_data.get("format") or {}
    streams = ffprobe_data.get("streams") or []
    vstream = next((s for s in streams if s.get("codec_type") == "video"), None) or {}
    astream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    info: dict[str, Any] = {}
    dur = _parse_ratio(fmt.get("duration"))
    if dur is None:
        dur = _parse_ratio(vstream.get("duration"))
    if dur is not None:
        info["duration_s"] = dur
    info["fps"] = _parse_ratio(vstream.get("avg_frame_rate")) or _parse_ratio(vstream.get("r_frame_rate"))
    if vstream.get("width"):
        info["width"] = int(vstream["width"])
    if vstream.get("height"):
        info["height"] = int(vstream["height"])
    info["video_codec"] = vstream.get("codec_name")
    info["has_audio"] = astream is not None
    tags = fmt.get("tags") or {}
    created = tags.get("creation_time") or vstream.get("tags", {}).get("creation_time")
    if created:
        info["container_creation_time_raw"] = created
        try:
            info["container_creation_time"] = parse_aware(str(created))
        except ValueError:
            pass
    return info


def _metadata_times(exif: dict, container: dict) -> tuple[list[datetime], list[tuple[str, datetime]]]:
    """返回 (带时区的元数据时间列表, 无时区元数据时间[(来源, naive)])。"""
    aware: list[tuple[str, datetime]] = []
    naive: list[tuple[str, datetime]] = []
    # ffprobe container creation_time 优先（通常是带 Z 的 UTC）
    ct = container.get("container_creation_time")
    if isinstance(ct, datetime):
        aware.append(("ffprobe:creation_time", ct))
    for tag in ("CreationDate", "DateTimeOriginal", "CreateDate", "MediaCreateDate", "TrackCreateDate", "ContentCreateDate"):
        val = exif.get(tag)
        if not val:
            continue
        dt, has_tz = parse_exif_datetime(str(val))
        if dt is None:
            continue
        (aware if has_tz else naive).append((f"exiftool:{tag}", dt))
    return [t for _, t in aware], naive


def file_fingerprint(path: str | Path, head_bytes: int = 2 << 20) -> str:
    """内容指纹：文件大小 + 前 2 MiB 的 SHA-256（大文件不做全量读取）。"""
    p = Path(path)
    size = p.stat().st_size
    h = hashlib.sha256()
    h.update(str(size).encode("ascii"))
    with open(p, "rb") as f:
        h.update(f.read(head_bytes))
    return h.hexdigest()


def probe_asset(
    path: str | Path,
    *,
    tz: timezone,
    tz_source: str = "config",
    exiftool: Optional[str] = None,
    ffprobe: str = "ffprobe",
    known_duration_s: Optional[float] = None,
) -> dict[str, Any]:
    """读取单个素材的元数据并确定开拍时间（不写库）。

    ``known_duration_s`` 用于测试/合成素材覆盖容器时长（不传则用 ffprobe 结果）。
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    kind = VIDEO_SUFFIX_KIND.get(p.suffix.lower(), "unknown")
    warnings: list[str] = []

    ff = run_ffprobe(p, ffprobe=ffprobe)
    container = _container_info(ff) if ff else {}
    exif = run_exiftool(p, exiftool=exiftool)
    if not ff:
        warnings.append("ffprobe 不可用或读取失败，容器信息缺失")
    if not exif:
        warnings.append("ExifTool 不可用或读取失败")

    duration_s = known_duration_s
    if duration_s is None:
        duration_s = container.get("duration_s")
    if duration_s is None and exif:
        duration_s = _parse_duration_value(exif.get("Duration"))
    if duration_s is None:
        warnings.append("无法确定素材时长")

    fps = container.get("fps")
    width = container.get("width")
    height = container.get("height")
    if exif and (width is None or height is None):
        size = exif.get("ImageSize")
        if isinstance(size, str) and "x" in size:
            try:
                w, h = size.lower().split("x", 1)
                width, height = int(w), int(h)
            except ValueError:
                pass

    fn_naive = parse_camera_filename(p.name)
    fn_local = fn_naive.replace(tzinfo=tz) if fn_naive else None
    aware_times, naive_times = _metadata_times(exif, container) if (exif or container) else ([], [])

    start: Optional[datetime] = None
    start_source = "unknown"
    start_tz_source: Optional[str] = None
    uncertainty_ms: Optional[int] = None

    if aware_times:
        start = aware_times[0]
        start_source = "metadata"
        start_tz_source = "metadata"
        uncertainty_ms = 1000
        if fn_local is not None:
            diff = abs((start - fn_local).total_seconds())
            if diff > 2.0:
                warnings.append(
                    f"元数据时间与文件名时间相差 {diff:.1f}s（文件名 {fn_local.isoformat()}），采用元数据时间"
                )
    elif fn_local is not None:
        start = fn_local
        start_source = "filename"
        start_tz_source = tz_source
        uncertainty_ms = 1000  # 文件名只到秒
        if naive_times:
            _, meta_naive = naive_times[0]
            diff = abs((meta_naive - fn_naive).total_seconds())
            if diff > 2.0:
                warnings.append(
                    f"无时区元数据时间 {meta_naive.isoformat()} 与文件名时间相差 {diff:.1f}s，采用文件名时间"
                )
    elif naive_times:
        src_name, meta_naive = naive_times[0]
        start = meta_naive.replace(tzinfo=tz)
        start_source = "metadata_naive_tz_assumed"
        start_tz_source = f"{tz_source}:assumed"
        uncertainty_ms = 1000
        warnings.append(f"{src_name} 无时区信息，已按配置时区 {tz} 补齐")
    else:
        warnings.append("无法确定开拍时间（文件名与元数据均不可用），需人工 --camera-start 指定")

    if kind == "lrf":
        warnings.append("LRF 为低清代理，需验证其与原始素材时间轴一致后再用于成片")

    fp = file_fingerprint(p)
    record = {
        "asset_id": "ast_" + fp[:12],
        "path": str(p.resolve()),
        "fingerprint": fp,
        "kind": kind,
        "start_utc": iso_utc(start) if start else None,
        "start_local": iso_local(start) if start else None,
        "tz_source": start_tz_source,
        "start_source": start_source,
        "uncertainty_ms": uncertainty_ms,
        "duration_ms": int(round(duration_s * 1000)) if duration_s is not None else None,
        "fps": fps,
        "width": width,
        "height": height,
        "projection": None,
        "probe": {
            "ffprobe": container,
            "exiftool": exif,
            "filename_time_local": fn_naive.isoformat() if fn_naive else None,
            "warnings": warnings,
        },
    }
    return record


def scan_media(media_root: str | Path) -> list[Path]:
    root = Path(media_root)
    if not root.exists():
        return []
    out: list[Path] = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in VIDEO_SUFFIX_KIND and not p.name.startswith("."):
            out.append(p)
    return out


def upsert_asset(conn, rec: dict, now_iso: str) -> None:
    with conn:
        conn.execute(
            """INSERT INTO asset(asset_id, path, fingerprint, kind, start_utc, start_local, tz_source,
                                  start_source, uncertainty_ms, duration_ms, fps, width, height,
                                  projection, probe_json, indexed_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(asset_id) DO UPDATE SET
                 path=excluded.path, fingerprint=excluded.fingerprint, kind=excluded.kind,
                 start_utc=excluded.start_utc, start_local=excluded.start_local,
                 tz_source=excluded.tz_source, start_source=excluded.start_source,
                 uncertainty_ms=excluded.uncertainty_ms, duration_ms=excluded.duration_ms,
                 fps=excluded.fps, width=excluded.width, height=excluded.height,
                 projection=excluded.projection, probe_json=excluded.probe_json,
                 indexed_at=excluded.indexed_at""",
            (
                rec["asset_id"], rec["path"], rec["fingerprint"], rec["kind"], rec["start_utc"],
                rec["start_local"], rec["tz_source"], rec["start_source"], rec["uncertainty_ms"],
                rec["duration_ms"], rec["fps"], rec["width"], rec["height"], rec["projection"],
                json.dumps(rec["probe"], ensure_ascii=False, default=str), now_iso,
            ),
        )


def index_media(
    conn,
    media_root: str | Path,
    *,
    tz: timezone,
    tz_source: str = "config",
    exiftool: Optional[str] = None,
    now_iso: Optional[str] = None,
) -> list[dict]:
    """扫描目录 → 探测 → 写入 asset 表；返回探测结果列表。"""
    from .timeutil import iso_utc as _iso_utc

    now = now_iso or _iso_utc(datetime.now(timezone.utc))
    results: list[dict] = []
    for f in scan_media(media_root):
        rec = probe_asset(f, tz=tz, tz_source=tz_source, exiftool=exiftool)
        upsert_asset(conn, rec, now)
        results.append(rec)
    return results
