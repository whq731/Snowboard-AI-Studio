"""关键帧确认图（frames）+ HUD 刻度条单测。"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from snowboard import frames as frames_mod  # noqa: E402
from snowboard import hud  # noqa: E402
from snowboard.errors import RenderError  # noqa: E402

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))

try:
    from PIL import Image  # noqa: F401
    HAS_PIL = True
except ImportError:  # pragma: no cover
    HAS_PIL = False


def _clip(**over):
    clip = {
        "clip_id": "2026-12-15-r07-s02",
        "asset_id": "ast_x",
        "asset_file": "synthetic.mp4",
        "run_id": "r7",
        "run_index": 7,
        "segment_index": 2,
        "source_in_s": 0.5,
        "source_out_s": 2.5,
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


def _edl(asset_file="synthetic.mp4"):
    return {
        "schema_version": 1, "preset": "test_small", "date": "2026-12-15",
        "canvas": {"width": 270, "height": 480, "fps": 15},
        "clips": [_clip(asset_file=asset_file)],
        "warnings": [],
    }


class ViewAtTests(unittest.TestCase):
    def test_interpolates_with_smoothstep_and_shortest_arc(self):
        keys = [{"t": 0.0, "yaw": 170.0, "pitch": 0.0, "fov": 100.0},
                {"t": 10.0, "yaw": -170.0, "pitch": 10.0, "fov": 120.0}]
        v = frames_mod.view_at(keys, 5.0)
        self.assertAlmostEqual(v["yaw"], 180.0, places=3)   # 170 → 180 → 190(= -170)
        self.assertAlmostEqual(v["pitch"], 5.0, places=3)
        self.assertAlmostEqual(v["fov"], 110.0, places=3)
        # smoothstep 在 25% 处 s=0.15625，不是线性 0.25
        v2 = frames_mod.view_at(keys, 2.5)
        self.assertAlmostEqual(v2["pitch"], 10.0 * 0.15625, places=3)
        # 线性缓动
        keys_lin = [dict(keys[0], ease="linear"), keys[1]]
        self.assertAlmostEqual(frames_mod.view_at(keys_lin, 2.5)["pitch"], 2.5, places=3)

    def test_clamps_outside_range_and_empty(self):
        keys = [{"t": 0.0, "yaw": 10.0, "pitch": 0.0, "fov": 90.0},
                {"t": 2.0, "yaw": 20.0, "pitch": 5.0, "fov": 95.0}]
        self.assertEqual(frames_mod.view_at(keys, -1.0)["yaw"], 10.0)
        self.assertEqual(frames_mod.view_at(keys, 9.0)["yaw"], 20.0)
        self.assertEqual(frames_mod.view_at([], 1.0)["fov"], 100.0)


class HudGaugeTests(unittest.TestCase):
    def test_gauge_bar_and_scale_labels(self):
        ass = hud.build_hud_ass(_clip(), date="2026-12-15", duration_s=2.0)
        self.assertIn("Style: HUDGauge", ass)
        self.assertIn("Style: HUDScale", ass)
        # 立刃 41.4/90 → 360*0.46=166px；速度 36.1/60 → 360*0.60167=217px
        self.assertIn("l 166 0 l 166 16", ass)
        self.assertIn("l 217 0 l 217 16", ass)
        self.assertIn("90°", ass)
        self.assertIn("60 km/h", ass)
        # 刻度条不是实时数据
        self.assertNotIn("实时", ass)

    def test_run_peak_row_hidden_when_identical_to_segment(self):
        clip = _clip()
        clip["hud"]["run_max_edge_angle_deg"] = 41.4   # 与分段相同
        clip["hud"]["run_max_speed_kmh"] = 36.1
        ass = hud.build_hud_ass(clip, date="2026-12-15", duration_s=2.0)
        self.assertNotIn("整趟峰值", ass)
        # 不同时才显示
        ass2 = hud.build_hud_ass(_clip(), date="2026-12-15", duration_s=2.0)
        self.assertIn("整趟峰值", ass2)

    def test_missing_metric_has_no_gauge(self):
        clip = _clip()
        clip["hud"]["max_edge_angle_deg"] = None
        clip["hud"]["max_speed_kmh"] = None
        ass = hud.build_hud_ass(clip, date="2026-12-15", duration_s=2.0)
        self.assertNotIn("l 0 0 l 360 0 l 360 16", ass)
        self.assertIn("整趟峰值", ass)  # 整趟值仍在，作为唯一立刃来源


@unittest.skipUnless(HAS_FFMPEG and HAS_PIL, "需要 ffmpeg + Pillow")
class GenerateFramesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.video = cls.dir / "synthetic.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-y", "-f", "lavfi",
            "-i", "testsrc2=size=270x480:rate=15:duration=3",
            "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", str(cls.video),
        ], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_generates_pngs_sheet_and_manifest(self):
        out_dir = self.dir / "out"
        res = frames_mod.generate_frames(
            _edl(), out_dir, project_dir=self.dir, times=[0.5, 1.5], hud_enabled=True,
        )
        self.assertEqual(len(res["frames"]), 2)
        for f in res["frames"]:
            p = Path(f)
            self.assertTrue(p.exists())
            self.assertEqual(Image.open(p).size, (270, 480))
        self.assertTrue(Path(res["sheet"]).exists())
        manifest = json.loads(Path(res["manifest"]).read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["frames"]), 2)
        self.assertEqual(manifest["frames"][0]["t_source_s"], 1.0)   # source_in 0.5 + 0.5
        self.assertEqual(manifest["frames"][1]["t_source_s"], 2.0)
        # 相邻帧不同（确实取到了视频不同时刻，而不是同一张静帧）
        b0 = Path(res["frames"][0]).read_bytes()
        b1 = Path(res["frames"][1]).read_bytes()
        self.assertNotEqual(b0, b1)

    def test_fractions_default_and_no_hud(self):
        out_dir = self.dir / "out_nohud"
        res = frames_mod.generate_frames(
            _edl(), out_dir, project_dir=self.dir, hud_enabled=False, make_sheet=False,
        )
        self.assertEqual(len(res["frames"]), 3)   # 0.2/0.5/0.8 × 2s
        self.assertIsNone(res["sheet"])
        names = [Path(f).name for f in res["frames"]]
        self.assertEqual(names, ["2026-12-15-r07-s02_f0.4s.png",
                                 "2026-12-15-r07-s02_f1.0s.png",
                                 "2026-12-15-r07-s02_f1.6s.png"])

    def test_out_of_range_time_rejected(self):
        with self.assertRaises(RenderError):
            frames_mod.generate_frames(_edl(), self.dir / "out_bad", project_dir=self.dir,
                                       times=[99.0], hud_enabled=False)

    def test_playback_rate_maps_to_source_time(self):
        edl = _edl()
        edl["clips"][0]["playback_rate"] = 0.5   # 慢放：clip 1.0s → 源 0.5s
        res = frames_mod.generate_frames(edl, self.dir / "out_slow", project_dir=self.dir,
                                         times=[1.0], hud_enabled=False, make_sheet=False)
        self.assertEqual(res["records"][0]["t_source_s"], 1.0)   # 0.5 + 1.0*0.5


if __name__ == "__main__":
    unittest.main()
