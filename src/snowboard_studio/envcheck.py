"""本机环境检查：硬件（CPU/GPU/显存/内存/磁盘）+ 外部工具 + 归档数据。

用途：M0 阶段第 1/2/3 项的落地检查，Windows / macOS / Linux 均可运行。
全部只读探测，不修改系统；缺少某工具不会抛异常，只在报告里记 ✗。

命令行入口::

    python -m snowboard_studio env-check
    python -m snowboard_studio env-check --json
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from . import __version__, ffmpeg_cmd, heygo_archive

# 外部工具：(key, 显示名, 探测命令, 说明)
_TOOLS: list[tuple[str, str, list[str], str]] = [
    ("ffmpeg", "FFmpeg", ["ffmpeg", "-version"], "视频裁剪/拼接/HUD 烧录，必需"),
    ("ffprobe", "ffprobe", ["ffprobe", "-version"], "读取容器时长/创建时间，可选"),
    ("exiftool", "ExifTool", ["exiftool", "-ver"], "读写媒体元数据，可选（M0 校验用）"),
    ("git", "Git", ["git", "--version"], "版本管理，开发必需"),
    ("node", "Node.js", ["node", "--version"], "仅 osvcut 等扩展模块需要，主链路不需要"),
]


def _run_capture(cmd: list[str], timeout: float = 15.0) -> tuple[int, str]:
    """运行命令并返回 (returncode, stdout+stderr)；失败返回 (-1, 错误信息)。"""
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False,
            encoding="utf-8", errors="replace",
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except FileNotFoundError:
        return -1, "not found"
    except subprocess.TimeoutExpired:
        return -1, "timeout"
    except Exception as exc:  # noqa: BLE001 - 探测失败不致命
        return -1, str(exc)


def _first_line(text: str) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _memory_gb() -> Optional[float]:
    """读取物理内存总量（GB）。Windows 用 GlobalMemoryStatusEx，类 Unix 走 sysctl/proc。"""
    try:
        if sys.platform == "win32":
            import ctypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return round(stat.ullTotalPhys / (1024 ** 3), 1)
            return None
        if sys.platform == "darwin":
            rc, out = _run_capture(["sysctl", "-n", "hw.memsize"])
            if rc == 0 and out.strip().isdigit():
                return round(int(out.strip()) / (1024 ** 3), 1)
            return None
        meminfo = Path("/proc/meminfo")
        if meminfo.exists():
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024 ** 2), 1)
    except Exception:  # noqa: BLE001
        return None
    return None


def _disk_gb(path: Path) -> Optional[dict]:
    try:
        usage = shutil.disk_usage(str(path))
        return {
            "path": str(path),
            "total_gb": round(usage.total / (1024 ** 3), 1),
            "free_gb": round(usage.free / (1024 ** 3), 1),
        }
    except OSError:
        return None


def _gpu_info() -> list[dict]:
    """探测 GPU：优先 nvidia-smi；Windows 回退到 PowerShell 查显卡名。"""
    gpus: list[dict] = []
    exe = shutil.which("nvidia-smi")
    if exe:
        rc, out = _run_capture([
            exe, "--query-gpu=name,memory.total,driver_version",
            "--format=csv,noheader,nounits",
        ])
        if rc == 0:
            for line in out.splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 3 and parts[0]:
                    gpus.append({
                        "name": parts[0],
                        "vram_mb": _safe_int(parts[1]),
                        "driver": parts[2],
                        "source": "nvidia-smi",
                    })
            if gpus:
                return gpus
    if sys.platform == "win32":
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if ps:
            rc, out = _run_capture([
                ps, "-NoProfile", "-Command",
                "Get-CimInstance Win32_VideoController | "
                "ForEach-Object { \"$($_.Name)|$($_.AdapterRAM)\" }",
            ])
            if rc == 0:
                for line in out.splitlines():
                    if "|" not in line:
                        continue
                    name, ram = line.rsplit("|", 1)
                    name = name.strip()
                    if not name:
                        continue
                    ram_i = _safe_int(ram)
                    # AdapterRAM 是 32 位字段，超过 4GB 会回绕；仅作粗略参考
                    gpus.append({
                        "name": name,
                        "vram_mb": round(ram_i / (1024 * 1024)) if ram_i else None,
                        "source": "Win32_VideoController（显存可能因 32 位字段不准）",
                    })
    return gpus


def _safe_int(value: Any) -> Optional[int]:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _find_dji_studio() -> Optional[str]:
    """在常见安装位置查找 DJI Studio 可执行文件。"""
    candidates: list[Path] = []
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if not base:
                continue
            for pattern in ("DJI/DJI Studio/*.exe", "DJI Studio/*.exe", "DJI/Studio/*.exe"):
                candidates.extend(Path(base).glob(pattern))
    elif sys.platform == "darwin":
        candidates.append(Path("/Applications/DJI Studio.app"))
    for c in candidates:
        if c.exists():
            return str(c)
    exe = shutil.which("DJI Studio")
    return exe


def _tool_report() -> dict[str, dict]:
    report: dict[str, dict] = {}
    for key, label, cmd, note in _TOOLS:
        exe = shutil.which(cmd[0])
        entry: dict[str, Any] = {
            "label": label,
            "found": bool(exe),
            "path": exe,
            "version": None,
            "note": note,
        }
        if exe:
            rc, out = _run_capture([exe] + cmd[1:])
            if rc == 0:
                entry["version"] = _first_line(out)
        report[key] = entry

    # ffmpeg 能力：libx264 编码器 + subtitles(libass) 滤镜
    ff = report["ffmpeg"].get("path")
    if ff:
        rc, out = _run_capture([ff, "-hide_banner", "-encoders"])
        report["ffmpeg"]["has_libx264"] = rc == 0 and "libx264" in out
        report["ffmpeg"]["has_subtitles_filter"] = bool(ffmpeg_cmd.has_subtitles_filter(ff))
    else:
        report["ffmpeg"]["has_libx264"] = False
        report["ffmpeg"]["has_subtitles_filter"] = False

    dji = _find_dji_studio()
    report["dji_studio"] = {
        "label": "DJI Studio",
        "found": bool(dji),
        "path": dji,
        "note": "把原始 .OSV 全景导出为 MP4（M0/M2 素材前置，可选）",
    }
    report["python"] = {
        "label": "Python",
        "found": True,
        "path": sys.executable,
        "version": platform.python_version(),
        "note": ">= 3.10",
    }
    return report


def _archive_report(root: Path) -> dict:
    days = heygo_archive.list_days(root)
    total_runs = 0
    details = 0
    for date in days:
        try:
            day = heygo_archive.load_day(root, date)
            total_runs += len(day.get("runs", []))
        except Exception:  # noqa: BLE001 - 损坏文件只计入报告
            continue
        details += len(heygo_archive.list_detail_run_ids(root, date))
    return {
        "root": str(root),
        "exists": root.exists(),
        "days": days,
        "day_count": len(days),
        "run_count": total_runs,
        "detail_run_count": details,
        "earliest": days[-1] if days else None,
        "latest": days[0] if days else None,
    }


def collect_environment(root: Optional[Path] = None) -> dict:
    """采集并返回完整环境报告（纯 dict，可直接 json.dump）。"""
    archive_root = Path(root) if root else heygo_archive.default_archive_root()
    disk_path = Path(__file__).resolve().parents[2]
    if not disk_path.exists():
        disk_path = Path.cwd()
    return {
        "project": "Snowboard-AI-Studio",
        "version": __version__,
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "os": platform.platform(),
            "is_windows": sys.platform == "win32",
            "python": platform.python_version(),
            "python_executable": sys.executable,
        },
        "hardware": {
            "cpu": platform.processor() or platform.machine(),
            "cpu_count": os.cpu_count(),
            "memory_gb": _memory_gb(),
            "disk": _disk_gb(disk_path),
            "gpus": _gpu_info(),
        },
        "tools": _tool_report(),
        "archive": _archive_report(archive_root),
    }


def _fmt_mem(gb: Optional[float]) -> str:
    return f"{gb} GB" if gb is not None else "未知"


def render_text(report: dict) -> str:
    """把环境报告格式化为人类可读文本（终端输出 / 文档粘贴用）。"""
    p = report["platform"]
    h = report["hardware"]
    lines: list[str] = []
    lines.append(f"== Snowboard AI Studio 环境检查（版本 {report['version']}）==")
    lines.append(f"时间: {report['checked_at']}")
    lines.append(f"系统: {p['os']} ({p['machine']})  is_windows={p['is_windows']}")
    lines.append(f"Python: {p['python']} @ {p['python_executable']}")
    lines.append("")
    lines.append("-- 硬件 --")
    lines.append(f"CPU: {h['cpu']}  ({h['cpu_count']} 逻辑核)")
    lines.append(f"内存: {_fmt_mem(h.get('memory_gb'))}")
    disk = h.get("disk")
    if disk:
        lines.append(
            f"磁盘: {disk['path']}  总计 {disk['total_gb']} GB / 可用 {disk['free_gb']} GB"
        )
    gpus = h.get("gpus") or []
    if not gpus:
        lines.append("GPU: 未检测到（无 nvidia-smi / 无 WMI 结果）")
    for g in gpus:
        vram = f"{g['vram_mb']} MB" if g.get("vram_mb") else "未知"
        lines.append(f"GPU: {g['name']}  显存≈{vram}  [{g.get('source', '')}]")
    lines.append("")
    lines.append("-- 工具 --")
    for key, t in report["tools"].items():
        mark = "OK " if t.get("found") else "缺失"
        ver = f"  {t.get('version')}" if t.get("version") else ""
        path = f"  ({t['path']})" if t.get("path") else ""
        lines.append(f"[{mark}] {t.get('label')}{ver}{path}")
        if key == "ffmpeg":
            lines.append(
                f"        libx264={t.get('has_libx264')}  subtitles(libass)={t.get('has_subtitles_filter')}"
            )
    lines.append("")
    a = report["archive"]
    lines.append("-- Heygo 归档 --")
    lines.append(f"目录: {a['root']}（存在={a['exists']}）")
    lines.append(
        f"雪日 {a['day_count']} 天 / {a['run_count']} 趟 / 明细 {a['detail_run_count']} 趟"
        f"  ({a['earliest']} ~ {a['latest']})"
    )
    return "\n".join(lines)
