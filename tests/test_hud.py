"""HUD（ASS 字幕）生成单元测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from snowboard_studio import hud  # noqa: E402

CLIP = {
    "clip_id": "2026-12-15-r07-s02",
    "run_index": 7,
    "segment_index": 2,
    "clip_start_s": 85.0,
    "clip_end_s": 119.0,
    "telemetry": {
        "iq": 117,
        "iq_dimensions": {"timing": 118.1, "pressure": 101.9, "flow": 116.2, "consistency": 98.8},
        "max_edge_angle_deg": 41.4,
        "max_speed_kmh": 36.1,
        "turn_count": 11,
        "tempo_turns_per_min": 19.32,
        "technique": "skidding",
        "turn_shape": "s_turn",
    },
    "highlight": {"status": "ready", "headline": "弯里的立刃衔接顺了"},
    "diagnosis": None,
}


class HudTests(unittest.TestCase):
    def test_ass_time(self):
        self.assertEqual(hud.ass_time(0), "0:00:00.00")
        self.assertEqual(hud.ass_time(1.5), "0:00:01.50")
        self.assertEqual(hud.ass_time(61.256), "0:01:01.26")
        self.assertEqual(hud.ass_time(3661.0), "1:01:01.00")
        self.assertEqual(hud.ass_time(-3), "0:00:00.00")

    def test_ass_escape(self):
        self.assertEqual(hud.ass_escape("a{b}c\nd"), "a（b）c d")

    def test_hud_lines_real_fields(self):
        lines = hud.hud_lines(dict(CLIP, _date="2026-12-15"))
        self.assertEqual(lines[0], ("HUD", "2026-12-15 · 第7趟 · 第3段 · IQ 117"))
        self.assertIn("立刃 41.4°", lines[1][1])
        self.assertIn("速度 36.1 km/h", lines[1][1])
        self.assertIn("11 弯", lines[1][1])
        self.assertIn("节奏 19.3/min", lines[1][1])
        self.assertIn("时机 118", lines[2][1])
        self.assertEqual(lines[3], ("HUDSub", "弯里的立刃衔接顺了"))

    def test_missing_fields_are_skipped_not_fabricated(self):
        clip = {
            "run_index": 3,
            "segment_index": -1,
            "telemetry": {"iq": 101},
            "diagnosis": None,
            "highlight": None,
        }
        lines = hud.hud_lines(clip)
        self.assertEqual(lines, [
            ("HUD", "第3趟 · IQ 101"),
        ])

    def test_tempo_zero_skipped(self):
        clip = {
            "run_index": 7,
            "segment_index": 0,
            "telemetry": {"iq": 117, "tempo_turns_per_min": 0},
        }
        lines = hud.hud_lines(clip)
        self.assertEqual(len(lines), 1)  # 只有标题，节奏 0 不展示

    def test_diagnosis_title_preferred(self):
        clip = {
            "run_index": 7,
            "segment_index": 0,
            "telemetry": {"iq": 92},
            "diagnosis": {"title": "弯形不对称-闭合与开放", "issue_id": "issue_closure_asymmetry"},
            "highlight": {"headline": "ignored"},
        }
        lines = hud.hud_lines(clip)
        self.assertEqual(lines[-1], ("HUDSub", "诊断 · 弯形不对称-闭合与开放"))

    def test_build_ass(self):
        text = hud.build_ass(CLIP, 34.0, date="2026-12-15", font="Microsoft YaHei")
        self.assertIn("[Script Info]", text)
        self.assertIn("PlayResX: 1920", text)
        self.assertIn("Style: HUD,Microsoft YaHei,54", text)
        self.assertIn("Dialogue: 0,0:00:00.00,0:00:34.00,HUD,,0,0,0,,2026-12-15 · 第7趟 · 第3段 · IQ 117", text)
        self.assertEqual(text.count("Dialogue:"), 4)

    def test_build_ass_custom_font_and_default_duration(self):
        text = hud.build_ass(CLIP, font="Noto Sans CJK SC")
        self.assertIn("Style: HUD,Noto Sans CJK SC,54", text)
        self.assertIn("0:00:34.00", text)  # duration 缺省用 clip_end_s - clip_start_s

    def test_build_ass_rejects_non_positive_duration(self):
        with self.assertRaises(ValueError):
            hud.build_ass(CLIP, 0.0)

    def test_write_ass_utf8(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            p = hud.write_ass(CLIP, Path(td) / "hud.ass", 34.0, date="2026-12-15")
            content = p.read_text(encoding="utf-8")
            self.assertIn("第7趟", content)


if __name__ == "__main__":
    unittest.main()
