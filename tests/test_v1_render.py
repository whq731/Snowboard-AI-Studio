"""M2 HUD 与竖屏渲染单测（渲染用例在缺少 ffmpeg/ffprobe 时自动跳过）。"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from snowboard import hud  # noqa: E402
from snowboard.render import probe_output, render_edl  # noqa: E402

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _clip(**over):
    clip = {
        "clip_id": "2026-12-15-r07-s02",
        "asset_id": "ast_x",
        "run_id": "r7",
        "run_index": 7,
        "segment_index": 2,
        "source_in_s": 1.0,
        "source_out_s": 3.0,
        "timeline_in_s": 0.0,
        "playback_rate": 1.0,
        "boundary_source": "inferred",
        "stats_scope": "source_segment",
        "hud": {
            "iq": 117, "max_edge_angle_deg": 41.4, "max_speed_kmh": 36.1,
            "turn_count": 11, "tempo_turns_per_min": 19.32,
            "iq_dimensions": {"timing": 118.1, "pressure": 101.9, "flow": 116.2, "consistency": 98.8},
            "run_max_edge_angle_deg": 51.1, "run_max_speed_kmh": 36.1,
            "highlight_headline": "弯里的立刃有起色了", "diagnosis_title": None,
        },
    }
    clip.update(over)
    return clip


def _edl(src_name: str, n_clips: int = 1):
    clips = []
    for i in range(n_clips):
        c = _clip(asset_file=src_name, timeline_in_s=float(i * 2), source_in_s=1.0 + i * 1.0,
                  source_out_s=3.0 + i * 1.0)
        clips.append(c)
    return {
        "schema_version": 1, "preset": "test_small", "date": "2026-12-15",
        "canvas": {"width": 270, "height": 480, "fps": 15},
        "clips": clips, "warnings": [],
    }


class HudTests(unittest.TestCase):
    def test_hud_contains_real_values_and_disclaimer(self):
        ass = hud.build_hud_ass(_clip(), date="2026-12-15", duration_s=2.0)
        self.assertIn("PlayResX: 1080", ass)
        self.assertIn("PlayResY: 1920", ass)
        self.assertIn("2026-12-15 · 第7趟 · 第3段", ass)
        self.assertIn("IQ 117", ass)
        self.assertIn("本段最大立刃", ass)
        self.assertIn("41.4°", ass)
        self.assertIn("本段最高速度", ass)
        self.assertIn("36.1 km/h", ass)
        self.assertIn("本段弯数", ass)
        self.assertIn("11 弯", ass)
        self.assertIn("节奏 19.3 弯/分", ass)
        self.assertIn("整趟峰值", ass)
        self.assertIn("立刃 51.1°", ass)
        self.assertIn("时机 118.1", ass)
        self.assertIn("弯里的立刃有起色了", ass)
        self.assertIn("数据来自 Heygo 原分段统计（非剪辑片段实测）", ass)
        # 不得出现伪造的实时字段
        for banned in ("实时", "曲线", "series"):
            self.assertNotIn(banned, ass)

    def test_missing_fields_are_hidden_not_fabricated(self):
        clip = _clip()
        clip["hud"] = {"iq": None, "max_edge_angle_deg": None, "max_speed_kmh": 30.0,
                       "turn_count": None, "iq_dimensions": {}}
        ass = hud.build_hud_ass(clip, date="2026-12-15", duration_s=2.0)
        self.assertNotIn("IQ ", ass)
        self.assertNotIn("立刃", ass)
        self.assertNotIn("弯数", ass)
        self.assertIn("本段最高速度", ass)
        self.assertIn("30.0 km/h", ass)
        # 缺失字幕/诊断时不编造底字幕
        self.assertNotIn("诊断 ·", ass)

    def test_diagnosis_title_wins_over_highlight(self):
        clip = _clip()
        clip["hud"]["diagnosis_title"] = "板尾甩出去了"
        ass = hud.build_hud_ass(clip, date="2026-12-15", duration_s=2.0)
        self.assertIn("诊断 · 板尾甩出去了", ass)
        self.assertNotIn("弯里的立刃有起色了", ass)

    def test_watermark_rendered(self):
        ass = hud.build_hud_ass(_clip(), date="2026-12-15", duration_s=2.0, watermark="合成测试素材")
        self.assertIn("合成测试素材", ass)

    def test_braces_are_escaped(self):
        clip = _clip()
        clip["hud"]["highlight_headline"] = "{fake\\b1} text"
        ass = hud.build_hud_ass(clip, date="2026-12-15", duration_s=2.0)
        self.assertNotIn("{fake", ass)
        self.assertIn("（fake", ass)


@unittest.skipUnless(HAS_FFMPEG, "需要 ffmpeg 与 ffprobe")
class RenderE2ETests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.src = self.dir / "CAM_20261215121830_0001_D.test.mp4"
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=270x480:rate=15:duration=8",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "64k", "-shortest", str(self.src),
        ]
        subprocess.run(cmd, capture_output=True, check=True, timeout=120)

    def tearDown(self):
        self.tmp.cleanup()

    def test_dry_run_builds_commands_without_output(self):
        out = self.dir / "dry.mp4"
        res = render_edl(_edl(self.src.name), out, source_root=self.dir, dry_run=True)
        self.assertTrue(res.dry_run)
        self.assertFalse(out.exists())
        self.assertEqual(len(res.commands), 2)  # 1 cut + 1 concat
        cut = res.commands[0]
        vf = cut[cut.index("-vf") + 1]
        self.assertIn("scale=270:480:force_original_aspect_ratio=increase", vf)
        self.assertIn("crop=270:480", vf)
        self.assertIn("subtitles=hud_00.ass", vf)
        self.assertEqual(res.expected_duration_s, 2.0)

    def test_render_vertical_clip_and_verify(self):
        out = self.dir / "out" / "test.mp4"
        res = render_edl(_edl(self.src.name), out, source_root=self.dir, preset="ultrafast", crf=30,
                         watermark="合成测试素材")
        self.assertTrue(out.exists())
        self.assertTrue(res.verified, res.verify_errors)
        self.assertEqual((res.width, res.height), (270, 480))
        self.assertEqual(res.video_codec, "h264")
        self.assertEqual(res.audio_codec, "aac")
        self.assertAlmostEqual(res.duration_s, 2.0, delta=0.3)
        info = probe_output(out)
        self.assertEqual(info["width"], 270)
        self.assertEqual(info["height"], 480)

    def test_render_two_clips_concat(self):
        out = self.dir / "out" / "two.mp4"
        res = render_edl(_edl(self.src.name, n_clips=2), out, source_root=self.dir, preset="ultrafast",
                         crf=30, hud_enabled=False)
        self.assertTrue(res.verified, res.verify_errors)
        self.assertEqual(res.clips, 2)
        self.assertAlmostEqual(res.duration_s, 4.0, delta=0.4)


if __name__ == "__main__":
    unittest.main()
