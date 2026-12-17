"""雪日复盘（M3）：离线模板报告（Markdown/JSON）+ 1080×1920 海报 PNG。

- 0 次 LLM 调用；只读取 SQLite 目录里的 Heygo 原始字段（含 day_report）。
- 区分「原始事实」（Heygo 字段/报告原文）与「模板建议」（训练重点）。
- 海报模板版式固定：只允许替换照片（``--photo``），其余区域不受照片影响。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .errors import SnowboardError
from .timeutil import iso_utc

ISSUE_FOCUS = {
    "issue_closure_asymmetry": ("完整弯形", "入弯与出弯保持对称，闭合与开放阶段都走完整弧线"),
    "issue_kicking_back_foot": ("前脚引导", "换刃时前腿先弯曲，把重心交给前脚，带着板头入弯"),
    "issue_early_edge": ("渐进立刃", "立刃沿弧线逐步加大，不突然砸刃"),
    "issue_late_edge": ("更早立刃", "在板头冲向山下之前就换到下一个刃上"),
}
DEFAULT_FOCUS = [
    ("前脚引导", "换刃时前腿先弯曲，把重心交给前脚，带板头入弯"),
    ("渐进立刃", "立刃沿弧线逐步加大，不突然砸刃"),
    ("完整弯形", "从入弯到出弯走完整弧线"),
    ("前后刃节奏", "前后刃换刃节奏保持均匀，不忽快忽慢"),
]

_DISCLAIMERS = [
    "IQ 与四维为 Heygo 展示分（可高于 100），score_version=unknown 时口径不明，不做跨版本绝对比较。",
    "分段落差之和与整趟落差口径不同，不直接累加；整趟 tempo=0 不解释为没有转弯。",
    "训练重点为本地模板建议，不是模型判断，也不代表 Heygo 官方结论。",
]


# ----------------------------- 数据汇总 -----------------------------


def build_recap(conn, date: str) -> dict[str, Any]:
    day = conn.execute("SELECT * FROM snow_day WHERE date = ?", (date,)).fetchone()
    if not day:
        raise SnowboardError(f"目录中没有 {date} 的归档，请先运行 ingest / archive")
    runs = conn.execute(
        "SELECT * FROM run WHERE day_id = ? ORDER BY run_index ASC", (date,)
    ).fetchall()
    if not runs:
        raise SnowboardError(f"{date} 没有任何趟记录")
    day_report = json.loads(day["report_json"]) if day["report_json"] else {}

    run_rows: list[dict] = []
    total_dist = total_dur = total_turns = 0.0
    for r in runs:
        m = json.loads(r["metrics_json"] or "{}")
        run_rows.append({
            "run_index": r["run_index"], "start_local": r["start_local"],
            "duration_s": round(r["duration_ms"] / 1000.0, 2),
            "distance_m": m.get("distance_m"), "vertical_drop_m": m.get("vertical_drop_m"),
            "iq": r["iq"], "max_speed_kmh": m.get("max_speed_kmh"),
            "max_edge_angle_deg": m.get("max_edge_angle_deg"),
            "turn_count": m.get("turn_count"), "has_detail": bool(r["has_detail"]),
        })
        total_dist += float(m.get("distance_m") or 0)
        total_dur += float(r["duration_ms"]) / 1000.0
        total_turns += float(m.get("turn_count") or 0)

    iqs = [r["iq"] for r in run_rows if r["iq"] is not None]
    speeds = [r["max_speed_kmh"] for r in run_rows if r["max_speed_kmh"] is not None]
    edges = [r["max_edge_angle_deg"] for r in run_rows if r["max_edge_angle_deg"] is not None]

    # 分段级亮点与诊断（来自 get_run 明细）
    seg_highlights: list[dict] = []
    diagnoses: list[dict] = []
    for r in runs:
        if not r["has_detail"]:
            continue
        for s in conn.execute(
            "SELECT * FROM segment WHERE run_id = ? ORDER BY idx ASC", (r["run_id"],)
        ).fetchall():
            hl = json.loads(s["highlight_json"]) if s["highlight_json"] else None
            dg = json.loads(s["diagnosis_json"]) if s["diagnosis_json"] else None
            if hl and hl.get("headline") and len(seg_highlights) < 3:
                seg_highlights.append({"run_index": r["run_index"], "seg": s["idx"] + 1,
                                       "headline": hl["headline"], "iq": json.loads(s["metrics_json"]).get("iq")})
            if dg and dg.get("title"):
                diagnoses.append({
                    "run_index": r["run_index"], "seg": s["idx"] + 1,
                    "issue_id": dg.get("issue_id"), "title": dg.get("title"),
                    "affected_turns": dg.get("affected_turns"), "total_turns": dg.get("total_turns"),
                })

    highlights: list[str] = list(day_report.get("highlights") or [])[:2]
    highlights += [f"第{h['run_index']}趟第{h['seg']}段：{h['headline']}" for h in seg_highlights[:2]]

    improvements = []
    for imp in day_report.get("improvements") or []:
        if isinstance(imp, dict) and imp.get("name"):
            improvements.append({"name": imp["name"], "summary": imp.get("summary") or ""})
    for dg in diagnoses[:2]:
        improvements.append({
            "name": dg["title"],
            "summary": f"第{dg['run_index']}趟第{dg['seg']}段（{dg.get('affected_turns')}/{dg.get('total_turns')} 弯）",
        })

    # 训练重点：优先用模板映射自诊断 issue_id，不足用 day_report.next_try / 默认项补齐
    focus: list[dict] = []
    seen = set()
    for dg in diagnoses:
        pair = ISSUE_FOCUS.get(dg.get("issue_id") or "")
        if pair and pair[0] not in seen:
            focus.append({"name": pair[0], "summary": pair[1], "source": "template_from_issue"})
            seen.add(pair[0])
    for name, summary in DEFAULT_FOCUS:
        if len(focus) >= 3:
            break
        if name not in seen:
            focus.append({"name": name, "summary": summary, "source": "template_default"})
            seen.add(name)
    focus = focus[:3]

    trend = []
    for d in conn.execute("SELECT date FROM snow_day ORDER BY date ASC").fetchall():
        dd = d["date"]
        rows = conn.execute("SELECT iq, metrics_json FROM run WHERE day_id = ?", (dd,)).fetchall()
        ms = [json.loads(r["metrics_json"] or "{}") for r in rows]
        trend.append({
            "date": dd, "runs": len(rows),
            "distance_km": round(sum(float(m.get("distance_m") or 0) for m in ms) / 1000.0, 2),
            "best_iq": max([r["iq"] for r in rows if r["iq"] is not None], default=None),
            "max_speed_kmh": max([m.get("max_speed_kmh") for m in ms if m.get("max_speed_kmh") is not None], default=None),
            "max_edge_angle_deg": max([m.get("max_edge_angle_deg") for m in ms if m.get("max_edge_angle_deg") is not None], default=None),
        })

    score_versions = sorted({str(r["score_version"]) for r in runs})
    return {
        "date": date,
        "generated_at": iso_utc(datetime.now(timezone.utc)),
        "source": {"fetched_at": day["fetched_at"], "raw_path": day["raw_path"]},
        "facts": {
            "run_count": len(runs),
            "total_distance_m": round(total_dist, 2),
            "total_distance_km": round(total_dist / 1000.0, 2),
            "total_duration_s": round(total_dur, 1),
            "total_turn_count": int(total_turns),
            "best_iq": max(iqs) if iqs else None,
            "max_speed_kmh": max(speeds) if speeds else None,
            "max_edge_angle_deg": max(edges) if edges else None,
            "score_versions": score_versions,
            "day_summary": day_report.get("short_summary"),
            "day_conclusion": day_report.get("conclusion"),
            "next_try": day_report.get("next_try"),
        },
        "runs": run_rows,
        "highlights": highlights,
        "diagnoses": diagnoses,
        "improvements": improvements,
        "training_focus": focus,
        "trend": trend,
        "disclaimers": list(_DISCLAIMERS),
    }


# ----------------------------- 模板报告 -----------------------------


def build_report_md(recap: dict) -> str:
    f = recap["facts"]
    lines: list[str] = []
    lines.append(f"# {recap['date']} 雪日复盘报告（离线模板）")
    lines.append("")
    lines.append(f"> 生成：{recap['generated_at']} · 数据来源：Heygo 离线归档 `data/raw/heygo/{recap['date']}/day.json` · 0 次 LLM 调用")
    lines.append("")
    lines.append("## 1. 雪日概览（原始事实）")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("|---|---|")
    lines.append(f"| 趟数 | {f['run_count']} 趟 |")
    lines.append(f"| 总里程 | {f['total_distance_km']} km |")
    lines.append(f"| 总滑行时长 | {f['total_duration_s']:.1f} s |")
    lines.append(f"| 总弯数 | {f['total_turn_count']} 弯 |")
    lines.append(f"| 最佳 IQ | {f['best_iq']}（score_version={', '.join(f['score_versions'])}） |")
    lines.append(f"| 最高速度 | {f['max_speed_kmh']} km/h |")
    lines.append(f"| 最大立刃 | {f['max_edge_angle_deg']}° |")
    lines.append("")
    if f.get("day_summary"):
        lines.append(f"**Heygo 当日摘要**：{f['day_summary']}")
        lines.append("")
    if f.get("day_conclusion"):
        lines.append(f"**Heygo 结论**：{f['day_conclusion']}")
        lines.append("")

    lines.append("## 2. 每趟明细（原始事实）")
    lines.append("")
    lines.append("| 趟 | 开始时间 | 时长(s) | 距离(m) | 落差(m) | IQ | 最高速(km/h) | 最大立刃(°) | 弯数 | 明细 |")
    lines.append("|---:|---|---:|---:|---:|---:|---:|---:|---:|---|")
    for r in recap["runs"]:
        lines.append(
            f"| {r['run_index']} | {r['start_local'][11:19]} | {r['duration_s']} | {r['distance_m']} | "
            f"{r['vertical_drop_m']} | {r['iq']} | {r['max_speed_kmh']} | {r['max_edge_angle_deg']} | "
            f"{r['turn_count']} | {'有' if r['has_detail'] else '—'} |"
        )
    lines.append("")

    lines.append("## 3. 技术亮点（Heygo highlight 原文）")
    lines.append("")
    if recap["highlights"]:
        for h in recap["highlights"]:
            lines.append(f"- {h}")
    else:
        lines.append("- （无）")
    lines.append("")

    lines.append("## 4. 诊断与待改善（Heygo 分段诊断 + 当日 improvements）")
    lines.append("")
    if recap["diagnoses"]:
        lines.append("| 趟 | 段 | 诊断 | 影响弯数 |")
        lines.append("|---:|---:|---|---|")
        for d in recap["diagnoses"]:
            lines.append(f"| {d['run_index']} | {d['seg']} | {d['title']} | {d['affected_turns']}/{d['total_turns']} |")
    else:
        lines.append("- 有明细的分段暂无诊断")
    lines.append("")
    for imp in recap["improvements"][:3]:
        lines.append(f"- **{imp['name']}**：{imp['summary']}")
    lines.append("")

    lines.append("## 5. 训练重点（本地模板建议，非模型判断）")
    lines.append("")
    for i, fc in enumerate(recap["training_focus"], start=1):
        lines.append(f"{i}. **{fc['name']}** — {fc['summary']}")
    if recap["facts"].get("next_try"):
        lines.append("")
        lines.append(f"> Heygo 建议下一次尝试：{recap['facts']['next_try']}")
    lines.append("")

    lines.append("## 6. 历史趋势（同口径归档，最近 10 个雪日）")
    lines.append("")
    lines.append("| 日期 | 趟数 | 里程(km) | 最佳 IQ | 最高速(km/h) | 最大立刃(°) |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for t in recap["trend"]:
        lines.append(f"| {t['date']} | {t['runs']} | {t['distance_km']} | {t['best_iq']} | {t['max_speed_kmh']} | {t['max_edge_angle_deg']} |")
    lines.append("")
    lines.append("> IQ 与四维为展示分且 `score_version=unknown`，上表仅展示归档值，不做跨日绝对比较。")
    lines.append("")
    lines.append("## 7. 数据口径与限制")
    lines.append("")
    for d in recap["disclaimers"]:
        lines.append(f"- {d}")
    lines.append("")
    return "\n".join(lines)


# ----------------------------- 海报（Pillow） -----------------------------

_PALETTE = {
    "bg_top": (7, 18, 36), "bg_bottom": (13, 42, 68),
    "accent": (95, 212, 255), "label": (127, 216, 255),
    "white": (245, 250, 255), "soft": (196, 222, 240),
    "card": (16, 38, 62), "card_edge": (42, 92, 126),
    "panel": (12, 30, 52),
}
PHOTO_RECT = (72, 268, 1008, 828)  # x1, y1, x2, y2

_FONT_CANDIDATES_BOLD = [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\simhei.ttf",
                         "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"]
_FONT_CANDIDATES_REG = [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
                        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"]


def _load_font(size: int, bold: bool = False):
    try:
        from PIL import ImageFont
    except ImportError as exc:  # pragma: no cover
        raise SnowboardError("生成海报需要 Pillow：pip install pillow") from exc
    for p in (_FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REG):
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size=size, index=0)
            except OSError:
                continue
    raise SnowboardError("找不到可用的中文字体（需要微软雅黑/黑体/Noto CJK）")


def _wrap(draw, text: str, font, max_w: int) -> list[str]:
    lines: list[str] = []
    for raw in str(text).splitlines() or [""]:
        cur = ""
        for ch in raw:
            if draw.textlength(cur + ch, font=font) <= max_w:
                cur += ch
            else:
                if cur:
                    lines.append(cur)
                cur = ch
        lines.append(cur)
    return lines


def _cover_crop(photo_path: str | Path, w: int, h: int):
    from PIL import Image

    im = Image.open(photo_path).convert("RGB")
    src_ratio = im.width / im.height
    dst_ratio = w / h
    if src_ratio > dst_ratio:
        new_h = h
        new_w = int(round(h * src_ratio))
    else:
        new_w = w
        new_h = int(round(w / src_ratio))
    im = im.resize((new_w, new_h), Image.LANCZOS)
    left = (new_w - w) // 2
    top = (new_h - h) // 2
    return im.crop((left, top, left + w, top + h))


def render_poster(recap: dict, out_png: str | Path, *, photo: Optional[str | Path] = None) -> Path:
    """绘制 1080×1920 冰蓝运动风海报；只替换照片区，其余区域与照片无关。"""
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:  # pragma: no cover
        raise SnowboardError("生成海报需要 Pillow：pip install pillow") from exc

    W, H = 1080, 1920
    C = _PALETTE
    img = Image.new("RGB", (W, H), C["bg_top"])
    draw = ImageDraw.Draw(img)
    # 竖向渐变背景（确定性）
    for y in range(H):
        t = y / (H - 1)
        col = tuple(int(C["bg_top"][i] * (1 - t) + C["bg_bottom"][i] * t) for i in range(3))
        draw.line([(0, y), (W, y)], fill=col)

    f_kicker = _load_font(30, bold=True)
    f_date = _load_font(96, bold=True)
    f_title = _load_font(38, bold=True)
    f_body = _load_font(32)
    f_small = _load_font(24)
    f_label = _load_font(26)
    f_value = _load_font(52, bold=True)

    # 顶部
    draw.text((72, 78), "SNOWBOARD AI STUDIO · 雪日复盘", font=f_kicker, fill=C["accent"])
    draw.text((68, 116), str(recap["date"]), font=f_date, fill=C["white"])
    tag = "离线模板 · 0 LLM"
    tw = draw.textlength(tag, font=f_small)
    draw.text((W - 72 - tw, 150), tag, font=f_small, fill=C["soft"])

    # 照片区（唯一允许替换的区域）
    x1, y1, x2, y2 = PHOTO_RECT
    pw, ph = x2 - x1, y2 - y1
    photo_layer = Image.new("RGB", (pw, ph), (10, 26, 46))
    pd = ImageDraw.Draw(photo_layer)
    for yy in range(ph):
        t = yy / max(1, ph - 1)
        col = (int(14 + 22 * t), int(44 + 44 * t), int(74 + 54 * t))
        pd.line([(0, yy), (pw, yy)], fill=col)
    if photo is not None:
        covered = _cover_crop(photo, pw, ph)
        photo_layer.paste(covered, (0, 0))
    else:
        pd.rectangle([0, 0, pw - 1, ph - 1], outline=C["card_edge"], width=2)
        hint = "照片区 · 用 --photo <文件> 替换"
        hw = pd.textlength(hint, font=f_body)
        pd.text(((pw - hw) / 2, ph / 2 - 20), hint, font=f_body, fill=C["soft"])
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, pw - 1, ph - 1], radius=36, fill=255)
    img.paste(photo_layer, (x1, y1), mask)

    # 数据卡 2×3
    f = recap["facts"]
    stats = [
        ("趟数", f"{f['run_count']} 趟"),
        ("总里程", f"{f['total_distance_km']} km"),
        ("最佳 IQ", f"{f['best_iq']}"),
        ("最高速度", f"{f['max_speed_kmh']} km/h"),
        ("最大立刃", f"{f['max_edge_angle_deg']}°"),
        ("总弯数", f"{f['total_turn_count']} 弯"),
    ]
    gap = 16
    cw = (936 - gap * 2) // 3
    ch = 132
    sx, sy = 72, 860
    for i, (label, value) in enumerate(stats):
        cx = sx + (i % 3) * (cw + gap)
        cy = sy + (i // 3) * (ch + gap)
        draw.rounded_rectangle([cx, cy, cx + cw, cy + ch], radius=24, fill=C["card"], outline=C["card_edge"], width=2)
        draw.text((cx + 26, cy + 20), label, font=f_label, fill=C["label"])
        draw.text((cx + 24, cy + 56), value, font=f_value, fill=C["white"])

    # 技术亮点
    y = 1160
    draw.text((72, y), "技术亮点", font=f_title, fill=C["accent"])
    y += 56
    hl_lines: list[str] = []
    for h in recap["highlights"][:2]:
        hl_lines += _wrap(draw, f"· {h}", f_body, 920)[:2]
    if not hl_lines:
        hl_lines = ["· 暂无 Heygo highlight 字段"]
    for ln in hl_lines[:3]:
        draw.text((84, y), ln, font=f_body, fill=C["white"])
        y += 44

    # 待改善
    y = max(y + 16, 1330)
    draw.text((72, y), "待改善", font=f_title, fill=C["accent"])
    y += 56
    imp_lines: list[str] = []
    for imp in recap["improvements"][:2]:
        imp_lines += _wrap(draw, f"· {imp['name']}：{imp['summary']}", f_body, 920)[:2]
    if not imp_lines:
        imp_lines = ["· 暂无明确诊断"]
    for ln in imp_lines[:3]:
        draw.text((84, y), ln, font=f_body, fill=C["white"])
        y += 44

    # 训练重点
    y = max(y + 10, 1512)
    draw.text((72, y), "训练重点（模板建议）", font=f_title, fill=C["accent"])
    y += 56
    focus_lines: list[str] = []
    for fc in recap["training_focus"][:3]:
        focus_lines += _wrap(draw, f"· {fc['name']} — {fc['summary']}", _load_font(28), 920)[:1]
    for ln in focus_lines[:3]:
        draw.text((84, y), ln, font=_load_font(28), fill=C["soft"])
        y += 40

    # 页脚
    draw.line([(72, 1748), (W - 72, 1748)], fill=C["card_edge"], width=2)
    draw.text((72, 1766), f"数据来源：Heygo 原始归档 · {f['run_count']} 趟 / {f['total_distance_km']} km · score_version={','.join(f['score_versions'])}",
              font=f_small, fill=C["soft"])
    draw.text((72, 1806), "训练建议为本地模板生成，非模型判断；海报除照片区外版式固定。", font=f_small, fill=C["soft"])
    draw.text((72, 1846), "Snowboard AI Studio · 离线生成 · 不上传任何照片或运动记录", font=f_small, fill=(120, 170, 200))

    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, format="PNG", optimize=True)
    return out


# ----------------------------- 统一入口 -----------------------------


def write_recap(
    conn,
    date: str,
    out_dir: str | Path,
    *,
    photo: Optional[str | Path] = None,
) -> dict[str, Any]:
    recap = build_recap(conn, date)
    d = Path(out_dir) / date
    d.mkdir(parents=True, exist_ok=True)
    json_path = d / f"recap_{date}.json"
    md_path = d / f"recap_{date}.md"
    png_path = d / f"poster_{date}.png"
    recap["artifacts"] = {"json": str(json_path), "report_md": str(md_path), "poster_png": str(png_path)}
    json_path.write_text(json.dumps(recap, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(build_report_md(recap), encoding="utf-8")
    render_poster(recap, png_path, photo=photo)
    return recap
