"""M1 时间同步与校准单测（DESIGN.md §6 / §12 核心测试用例）。"""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from snowboard.sync import (  # noqa: E402
    Anchor, AssetWindow, Calibration, compute_calibration, heygo_to_video_seconds,
    map_interval,
)
from snowboard.timeutil import iso_utc, parse_aware, parse_tz_offset  # noqa: E402

CST = parse_tz_offset("+08:00")
CAM = parse_aware("2026-12-15T12:18:30+08:00")


def _calib(offset_ms: float = 0.0, drift: float = 0.0, cam=CAM) -> Calibration:
    return Calibration(offset_ms=offset_ms, drift=drift, residual_ms=0.0,
                       confidence="high", ref_camera_utc=iso_utc(cam), anchors=[])


def _asset(asset_id="ast_a", start=CAM, duration_s=180.0, path=None) -> AssetWindow:
    return AssetWindow(asset_id=asset_id, path=path, camera_start=start,
                       duration_ms=int(round(duration_s * 1000)))


class SampleMappingTests(unittest.TestCase):
    """DESIGN.md §12 核心样例：相机 12:18:30 开拍、delta=0 → 段3 105–139s，段4 139–177.36s。"""

    H_SEG3 = parse_aware("2026-12-15T12:20:15+08:00")   # 段3 起点（idx=2）
    H_SEG3_END = parse_aware("2026-12-15T12:20:49+08:00")
    H_SEG4_END = parse_aware("2026-12-15T12:21:27.360+08:00")

    def test_sample_segment3_maps_to_105_139(self):
        mp = map_interval(self.H_SEG3, self.H_SEG3_END, _calib(), [_asset()])
        self.assertEqual(mp.status, "full")
        self.assertEqual(len(mp.pieces), 1)
        self.assertAlmostEqual(mp.pieces[0].video_in_s, 105.0, places=2)
        self.assertAlmostEqual(mp.pieces[0].video_out_s, 139.0, places=2)

    def test_sample_segment4_maps_to_139_177_36(self):
        mp = map_interval(self.H_SEG3_END, self.H_SEG4_END, _calib(), [_asset()])
        self.assertEqual(mp.status, "full")
        self.assertAlmostEqual(mp.pieces[0].video_in_s, 139.0, places=2)
        self.assertAlmostEqual(mp.pieces[0].video_out_s, 177.36, places=2)

    def test_positive_delta_shifts_earlier(self):
        # 锚点：视频 103s 处的事件，Heygo 时间是 12:20:15 → delta = +2s
        cal = compute_calibration(CAM, [Anchor(video_s=103.0, heygo_time=self.H_SEG3)])
        self.assertAlmostEqual(cal.offset_ms, 2000.0, places=0)
        self.assertEqual(cal.confidence, "low")
        mp = map_interval(self.H_SEG3, self.H_SEG3_END, cal, [_asset()])
        self.assertEqual(mp.status, "full")
        self.assertAlmostEqual(mp.pieces[0].video_in_s, 103.0, places=2)
        self.assertAlmostEqual(mp.pieces[0].video_out_s, 137.0, places=2)

    def test_negative_delta_shifts_later(self):
        cal = compute_calibration(CAM, [Anchor(video_s=107.0, heygo_time=self.H_SEG3)])
        self.assertAlmostEqual(cal.offset_ms, -2000.0, places=0)
        mp = map_interval(self.H_SEG3, self.H_SEG3_END, cal, [_asset()])
        self.assertAlmostEqual(mp.pieces[0].video_in_s, 107.0, places=2)
        self.assertAlmostEqual(mp.pieces[0].video_out_s, 141.0, places=2)

    def test_heygo_to_video_seconds_helper(self):
        self.assertAlmostEqual(
            heygo_to_video_seconds(self.H_SEG3, CAM, _calib(offset_ms=2000.0)), 103.0, places=3
        )


class CoverageTests(unittest.TestCase):
    H3 = parse_aware("2026-12-15T12:20:15+08:00")
    H3_END = parse_aware("2026-12-15T12:20:49+08:00")

    def test_partial_coverage_reports_gap(self):
        mp = map_interval(self.H3, self.H3_END, _calib(), [_asset(duration_s=120.0)])
        self.assertEqual(mp.status, "partial")
        self.assertAlmostEqual(mp.pieces[0].video_in_s, 105.0, places=2)
        self.assertAlmostEqual(mp.pieces[0].video_out_s, 120.0, places=2)
        self.assertTrue(mp.gaps)
        self.assertAlmostEqual(mp.gaps[0][0], 15.0, places=2)  # 区间起点后 15s 开始缺
        self.assertAlmostEqual(mp.gaps[0][1], 19.0, places=2)
        self.assertTrue(any("覆盖不完整" in w for w in mp.warnings))

    def test_no_coverage(self):
        other = _asset(start=parse_aware("2026-12-15T14:00:00+08:00"))
        mp = map_interval(self.H3, self.H3_END, _calib(), [other])
        self.assertEqual(mp.status, "none")
        self.assertFalse(mp.pieces)
        self.assertTrue(mp.warnings)

    def test_multiple_adjacent_files_split_interval(self):
        a = _asset("ast_a", start=CAM, duration_s=120.0)  # 覆盖到 12:20:30
        b = _asset("ast_b", start=CAM + timedelta(seconds=120), duration_s=60.0)
        mp = map_interval(self.H3, self.H3_END, _calib(), [a, b])
        self.assertEqual(mp.status, "full")
        self.assertEqual([p.asset_id for p in mp.pieces], ["ast_a", "ast_b"])
        self.assertAlmostEqual(mp.pieces[0].video_in_s, 105.0, places=2)
        self.assertAlmostEqual(mp.pieces[0].video_out_s, 120.0, places=2)
        self.assertAlmostEqual(mp.pieces[1].video_in_s, 0.0, places=2)
        self.assertAlmostEqual(mp.pieces[1].video_out_s, 19.0, places=2)
        self.assertTrue(any("2 个素材" in w for w in mp.warnings))

    def test_duplicate_assets_flagged_conflict_not_silently_picked(self):
        a = _asset("ast_a", start=CAM, duration_s=180.0)
        b = _asset("ast_b", start=CAM, duration_s=180.0)
        mp = map_interval(self.H3, self.H3_END, _calib(), [a, b])
        self.assertEqual(mp.status, "conflict")
        self.assertEqual(len(mp.pieces), 2)
        self.assertIn(("ast_a", "ast_b"), [tuple(sorted(c)) for c in mp.conflicts])
        self.assertTrue(any("重复素材" in w for w in mp.warnings))

    def test_missing_asset_resolution_does_not_guess(self):
        # 素材自身开拍时间未知 → asset_windows_from_db 不会把它当成可映射素材
        import sqlite3
        from snowboard import db as db_mod
        from snowboard.sync import asset_windows_from_db

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        db_mod.init_db(conn)
        with conn:
            conn.execute(
                """INSERT INTO asset(asset_id, path, fingerprint, kind, start_utc, start_local, tz_source,
                                      start_source, uncertainty_ms, duration_ms, fps, width, height,
                                      projection, probe_json, indexed_at)
                   VALUES ('ast_x','C:/none/x.mp4','fp','mp4',NULL,NULL,NULL,'unknown',NULL,10000,30,1080,1920,NULL,'{}','2026-12-17T00:00:00Z')"""
            )
        self.assertEqual(asset_windows_from_db(conn), [])


class CalibrationTests(unittest.TestCase):
    H3 = parse_aware("2026-12-15T12:20:15+08:00")

    def test_single_anchor_low_confidence(self):
        cal = compute_calibration(CAM, [Anchor(105.0, self.H3)])
        self.assertEqual(cal.offset_ms, 0.0)
        self.assertEqual(cal.confidence, "low")
        self.assertEqual(len(cal.anchors), 1)

    def test_two_consistent_anchors_high_confidence(self):
        h_end = parse_aware("2026-12-15T12:20:49+08:00")
        cal = compute_calibration(CAM, [Anchor(105.0, self.H3), Anchor(139.0, h_end)])
        self.assertAlmostEqual(cal.offset_ms, 0.0, places=3)
        self.assertEqual(cal.residual_ms, 0.0)
        self.assertEqual(cal.confidence, "high")

    def test_two_anchors_with_inconsistency_degrade(self):
        h_end = parse_aware("2026-12-15T12:20:51+08:00")  # 晚 2s → 残差大
        cal = compute_calibration(CAM, [Anchor(105.0, self.H3), Anchor(139.0, h_end)])
        self.assertGreater(cal.residual_ms, 500)
        self.assertEqual(cal.confidence, "low")

    def test_linear_drift_fit_and_roundtrip(self):
        d0, k = 2.0, 0.001  # delta(v) = 2 + 0.001*v 秒
        v1, v2 = 0.0, 1000.0
        h1 = CAM + timedelta(seconds=v1 + d0 + k * v1)
        h2 = CAM + timedelta(seconds=v2 + d0 + k * v2)
        cal = compute_calibration(CAM, [Anchor(v1, h1), Anchor(v2, h2)])
        self.assertAlmostEqual(cal.offset_ms, 2000.0, delta=1.0)
        self.assertAlmostEqual(cal.drift, k, places=6)
        self.assertLess(cal.residual_ms, 1.0)
        self.assertEqual(cal.confidence, "high")
        # 任意中间时刻：映射回视频秒数应等于真实 v
        for v in (0.0, 250.0, 700.0, 1000.0):
            h = CAM + timedelta(seconds=v + d0 + k * v)
            got = heygo_to_video_seconds(h, CAM, cal)
            self.assertAlmostEqual(got, v, delta=0.05)

    def test_anchor_requires_aware_datetime(self):
        from snowboard.errors import SyncError

        with self.assertRaises(SyncError):
            compute_calibration(CAM, [Anchor(105.0, datetime(2026, 12, 15, 12, 20, 15))])
        with self.assertRaises(SyncError):
            compute_calibration(datetime(2026, 12, 15, 12, 18, 30), [Anchor(105.0, self.H3)])


class TimezoneAndCrossDayTests(unittest.TestCase):
    def test_cross_midnight_mapping(self):
        cam = parse_aware("2026-12-15T23:55:00+08:00")
        h0 = parse_aware("2026-12-16T00:00:30+08:00")
        h1 = parse_aware("2026-12-16T00:01:00+08:00")
        cal = _calib(offset_ms=0.0, cam=cam)
        mp = map_interval(h0, h1, cal, [_asset(start=cam, duration_s=600.0)])
        self.assertEqual(mp.status, "full")
        self.assertAlmostEqual(mp.pieces[0].video_in_s, 330.0, places=2)
        self.assertAlmostEqual(mp.pieces[0].video_out_s, 360.0, places=2)

    def test_same_instant_different_offsets_equivalent(self):
        cam_cst = parse_aware("2026-12-15T12:18:30+08:00")
        cam_utc = cam_cst.astimezone(timezone.utc)
        h = parse_aware("2026-12-15T04:20:15Z")
        c1 = _calib(cam=cam_cst)
        c2 = _calib(cam=cam_utc)
        a1 = map_interval(h, h + timedelta(seconds=34), c1, [_asset(start=cam_cst)])
        a2 = map_interval(h, h + timedelta(seconds=34), c2, [_asset(start=cam_utc)])
        self.assertAlmostEqual(a1.pieces[0].video_in_s, a2.pieces[0].video_in_s, places=3)
        self.assertAlmostEqual(a1.pieces[0].video_in_s, 105.0, places=3)


if __name__ == "__main__":
    unittest.main()
