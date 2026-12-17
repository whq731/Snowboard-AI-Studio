"""M1 候选评分与 EDL v1 单测。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from snowboard import db as db_mod  # noqa: E402
from snowboard import ingest as ingest_mod  # noqa: E402
from snowboard.config import get_preset, load_config  # noqa: E402
from snowboard.edl import (  # noqa: E402
    SegmentView, build_edl, input_hash, percentile_ranks, save_edl, score_segments,
    validate_edl,
)
from snowboard.errors import EdlError  # noqa: E402
from snowboard.paths import DEFAULT_RAW_ROOT  # noqa: E402
from snowboard.sync import AssetWindow, Calibration  # noqa: E402
from snowboard.timeutil import iso_utc, parse_aware  # noqa: E402

CAM = parse_aware("2026-12-15T12:18:30+08:00")


def _calib(offset_ms: float = 0.0) -> Calibration:
    return Calibration(offset_ms=offset_ms, drift=0.0, residual_ms=0.0, confidence="high",
                       ref_camera_utc=iso_utc(CAM), anchors=[])


ASSET = AssetWindow(asset_id="ast_demo", path=r"C:\fake\CAM_20261215121830_0001_D.test.mp4",
                    camera_start=CAM, duration_ms=180000, kind="mp4")


class ScoreTests(unittest.TestCase):
    def test_percentile_ranks(self):
        self.assertEqual(percentile_ranks([10, 20, 30, None]), [0.0, 0.5, 1.0, None])
        self.assertEqual(percentile_ranks([5, 5]), [0.5, 0.5])
        self.assertEqual(percentile_ranks([7]), [0.5])
        self.assertEqual(percentile_ranks([None, None]), [None, None])

    def _seg(self, run_id, idx, iq=None, flow=None, edge=None, timing=None, consistency=None):
        dims = {}
        if flow is not None:
            dims["flow"] = flow
        if timing is not None:
            dims["timing"] = timing
        if consistency is not None:
            dims["consistency"] = consistency
        m = {"iq": iq, "iq_dimensions": dims, "max_edge_angle_deg": edge}
        return SegmentView(run_id=run_id, run_index=1, idx=idx,
                           start=CAM, end=CAM, start_local="", end_local="",
                           boundary_source="next_segment_start", metrics=m)

    def test_weights_and_missing_metric_renormalized(self):
        weights = {"iq": 0.30, "flow": 0.25, "edge": 0.20, "timing": 0.15, "consistency": 0.10}
        segs = [
            self._seg("r", 0, iq=100, edge=20.0),   # 缺 flow/timing/consistency
            self._seg("r", 1, iq=120, edge=40.0),
        ]
        out = score_segments(segs, weights)
        # 只有 iq 与 edge 可用：权重和 0.30+0.20=0.50
        ev = out[("r", 1)]["evidence"]
        self.assertAlmostEqual(ev["weights_used_sum"], 0.5)
        self.assertEqual(set(ev["missing"]), {"flow", "timing", "consistency"})
        self.assertAlmostEqual(out[("r", 0)]["score"], 0.0)
        self.assertAlmostEqual(out[("r", 1)]["score"], 1.0)

    def test_single_metric_missing_set_scores_zero(self):
        out = score_segments([self._seg("r", 0)], {"iq": 0.3, "flow": 0.7})
        self.assertEqual(out[("r", 0)]["score"], 0.0)
        self.assertEqual(out[("r", 0)]["evidence"]["weights_used_sum"], 0.0)

    def test_score_ignores_speed_metric(self):
        weights = {"iq": 0.30, "flow": 0.25, "edge": 0.20, "timing": 0.15, "consistency": 0.10}
        segs = [self._seg("r", 0, iq=100, edge=20.0), self._seg("r", 1, iq=100, edge=20.0)]
        segs[1].metrics["max_speed_kmh"] = 80.0  # 速度不应影响得分
        out = score_segments(segs, weights)
        self.assertEqual(out[("r", 0)]["score"], out[("r", 1)]["score"])


class EdlBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp.name) / "catalog.sqlite"
        cls.conn = db_mod.connect(cls.db_path)
        db_mod.init_db(cls.conn, now_iso="2026-12-17T00:00:00Z")
        ingest_mod.ingest_all(cls.conn, DEFAULT_RAW_ROOT)
        cls.cfg = load_config()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls.tmp.cleanup()

    def test_edl_30s_vertical_baseline(self):
        edl = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                        run_index=7, calibration=_calib(), assets=[ASSET])
        self.assertEqual(validate_edl(edl), [])
        self.assertEqual(edl["schema_version"], 1)
        self.assertEqual(edl["preset"], "tiktok_30s")
        self.assertEqual(edl["canvas"], {"width": 1080, "height": 1920, "fps": 30})
        self.assertEqual(len(edl["clips"]), 3)
        self.assertAlmostEqual(edl["selection"]["achieved_duration_s"], 30.0, places=3)
        self.assertEqual([c["timeline_in_s"] for c in edl["clips"]], [0.0, 10.0, 20.0])
        # 顺序：第4段(0.80) > 第3段(0.65) > 第2段；第1段（无诊断/低分）不入选
        self.assertEqual([c["segment_index"] for c in edl["clips"]], [3, 2, 1])
        first, second, third = edl["clips"]
        # 第4段（idx=3）：119–157.36 → 视频 139–157.36，取前 10s
        self.assertEqual((first["source_in_s"], first["source_out_s"]), (139.0, 149.0))
        self.assertEqual((second["source_in_s"], second["source_out_s"]), (105.0, 115.0))
        self.assertEqual((third["source_in_s"], third["source_out_s"]), (70.0, 80.0))
        # 真实字段一致
        h = first["hud"]
        self.assertEqual(h["iq"], 109)
        self.assertEqual(h["max_edge_angle_deg"], 51.1)
        self.assertEqual(h["max_speed_kmh"], 36.1)
        self.assertEqual(h["turn_count"], 12)
        self.assertEqual(h["iq_dimensions"], {"timing": 121.8, "pressure": 103.9, "flow": 124, "consistency": 103.3})
        self.assertEqual(h["run_max_edge_angle_deg"], 51.1)
        self.assertEqual(h["run_max_speed_kmh"], 36.1)
        h2 = second["hud"]
        self.assertEqual(h2["iq"], 117)
        self.assertEqual(h2["iq_dimensions"]["flow"], 116.2)
        # 契约字段
        for c in edl["clips"]:
            self.assertEqual(c["stats_scope"], "source_segment")
            self.assertEqual(c["boundary_source"], "inferred")
            self.assertEqual(c["review_status"], "pending")
            self.assertEqual(c["playback_rate"], 1.0)
            self.assertEqual(c["view"], {"yaw": 0, "pitch": 0, "fov": 90})
            self.assertEqual(c["run_id"], "073ed983-c281-702f-eb52-784554f49fd8")
        self.assertTrue(any("score_version=unknown" in w for w in edl["warnings"]))

    def test_uncalibrated_warning_when_no_calibration(self):
        edl = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                        run_index=7, assets=[ASSET])
        cal = edl["calibration"]
        self.assertEqual(cal["confidence"], "uncalibrated")
        self.assertEqual(cal["offset_ms"], 0.0)
        self.assertTrue(any("未校准" in w for w in edl["warnings"]))

    def test_positive_delta_shifts_clip_sources(self):
        edl = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                        run_index=7, calibration=_calib(offset_ms=2000.0), assets=[ASSET])
        first, second, third = edl["clips"]
        self.assertEqual((first["source_in_s"], first["source_out_s"]), (137.0, 147.0))
        self.assertEqual((second["source_in_s"], second["source_out_s"]), (103.0, 113.0))
        self.assertEqual((third["source_in_s"], third["source_out_s"]), (68.0, 78.0))

    def test_short_preset_15s(self):
        edl = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_15s", cfg=self.cfg,
                        run_index=7, calibration=_calib(), assets=[ASSET])
        self.assertAlmostEqual(edl["selection"]["achieved_duration_s"], 15.0, places=3)
        self.assertEqual(len(edl["clips"]), 2)  # 8s + 7s

    def test_conflict_assets_make_edl_fail_instead_of_guessing(self):
        dup = AssetWindow(asset_id="ast_dup", path=None, camera_start=CAM, duration_ms=180000, kind="mp4")
        with self.assertRaises(EdlError):
            build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                      run_index=7, calibration=_calib(), assets=[ASSET, dup])

    def test_partial_coverage_asset_still_yields_clips_with_warning(self):
        short = AssetWindow(asset_id="ast_short", path=None, camera_start=CAM, duration_ms=125000, kind="mp4")
        # 125s 覆盖到 12:20:35：段2（105–139）只覆盖 105–125 → partial
        edl = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                        run_index=7, calibration=_calib(), assets=[short])
        self.assertTrue(edl["clips"])
        self.assertTrue(any("覆盖不完整" in w or "无法自动选片" in w for w in edl["warnings"]))
        self.assertTrue(any(c["mapping_status"] == "partial" for c in edl["clips"]))

    def test_validate_edl_catches_tampering(self):
        edl = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                        run_index=7, calibration=_calib(), assets=[ASSET])
        bad = dict(edl)
        bad["clips"] = [dict(c) for c in edl["clips"]]
        bad["clips"][1]["timeline_in_s"] = 12.0  # 不连续
        self.assertTrue(any("不连续" in e for e in validate_edl(bad)))
        bad2 = dict(edl)
        bad2["clips"] = [dict(edl["clips"][0], source_out_s=100.0, source_in_s=105.0)]
        self.assertTrue(any("source_out_s" in e for e in validate_edl(bad2)))
        bad3 = dict(edl)
        bad3["clips"] = [dict(edl["clips"][0], stats_scope="clip")]
        self.assertTrue(any("stats_scope" in e for e in validate_edl(bad3)))

    def test_save_and_reload_and_input_hash(self):
        edl = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                        run_index=7, calibration=_calib(), assets=[ASSET])
        p = save_edl(edl, Path(self.tmp.name) / "proj")
        self.assertTrue(p.exists())
        h1 = input_hash(edl)
        edl2 = dict(edl, generated_at="2099-01-01T00:00:00Z")
        self.assertEqual(h1, input_hash(edl2))

    def test_presets_are_vertical_1080x1920(self):
        for name, target in (("tiktok_15s", 15.0), ("tiktok_30s", 30.0), ("tiktok_60s", 60.0),
                             ("tiktok_30s_top2", 30.0)):
            p = get_preset(self.cfg, name)
            self.assertEqual(p["canvas"], {"width": 1080, "height": 1920, "fps": 30})
            self.assertEqual(p["target_duration_s"], target)

    def test_top2_preset_takes_two_longest_top_segments(self):
        p = get_preset(self.cfg, "tiktok_30s_top2")
        self.assertEqual((p["max_clips"], p["max_clip_s"]), (2, 15.0))


if __name__ == "__main__":
    unittest.main()
