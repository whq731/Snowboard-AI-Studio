"""Heygo 归档读取层单元测试（使用仓库内真实归档数据）。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from snowboard_studio import heygo_archive as ha  # noqa: E402
from snowboard_studio.models import ArchiveError, parse_iso  # noqa: E402

ARCHIVE = ROOT / "data" / "heygo"
DATE = "2026-12-15"
BEST_RUN_ID = "073ed983-c281-702f-eb52-784554f49fd8"  # 第 7 趟，IQ 117，4 段


class ArchiveReadTests(unittest.TestCase):
    def test_archive_snapshot_counts(self):
        days = ha.list_days(ARCHIVE)
        self.assertEqual(len(days), 10)
        self.assertEqual(days[0], "2026-12-15")
        self.assertEqual(days[-1], "2026-11-29")
        total = sum(len(ha.load_day(ARCHIVE, d)["runs"]) for d in days)
        self.assertEqual(total, 132)

    def test_load_day_2026_12_15(self):
        day = ha.load_day(ARCHIVE, DATE)
        self.assertEqual(day["date"], DATE)
        self.assertEqual(len(day["runs"]), 17)
        self.assertEqual(day["archive"]["source"], "Heygo MCP get_day")
        self.assertTrue(day["archive"]["fetched_at"])

    def test_missing_day_raises(self):
        with self.assertRaises(ArchiveError):
            ha.load_day(ARCHIVE, "1999-01-01")

    def test_chronological_runs_is_sorted_and_not_mutating(self):
        day = ha.load_day(ARCHIVE, DATE)
        before = [r["run_id"] for r in day["runs"]]
        runs = ha.chronological_runs(day)
        starts = [r["start_time"] for r in runs]
        self.assertEqual(starts, sorted(starts))
        # 原 day 不受影响（不得被插入 _run_index 等脏字段）
        self.assertEqual([r["run_id"] for r in day["runs"]], before)
        for r in ha.load_day(ARCHIVE, DATE)["runs"]:
            self.assertNotIn("_run_index", r)

    def test_run_index_map_and_run_at_index(self):
        day = ha.load_day(ARCHIVE, DATE)
        idx = ha.run_index_map(day)
        self.assertEqual(idx[BEST_RUN_ID], 7)
        self.assertEqual(ha.run_at_index(day, 7)["run_id"], BEST_RUN_ID)
        with self.assertRaises(ArchiveError):
            ha.run_at_index(day, 0)
        with self.assertRaises(ArchiveError):
            ha.run_at_index(day, 18)

    def test_find_nearest_run(self):
        day = ha.load_day(ARCHIVE, DATE)
        target = parse_iso("2026-12-15T12:18:55+08:00")
        found = ha.find_nearest_run(day, target)
        self.assertIsNotNone(found)
        run, index, diff = found
        self.assertEqual(run["run_id"], BEST_RUN_ID)
        self.assertEqual(index, 7)
        self.assertEqual(diff, -5.0)  # run.start - target
        # 超出容差返回 None
        self.assertIsNone(ha.find_nearest_run(day, parse_iso("2026-12-15T20:00:00+08:00"), tolerance_s=60))

    def test_details_listing(self):
        ids = ha.list_detail_run_ids(ARCHIVE, DATE)
        self.assertEqual(len(ids), 6)
        self.assertIn(BEST_RUN_ID, ids)
        detail = ha.load_run_detail(ARCHIVE, DATE, BEST_RUN_ID)
        self.assertIsNotNone(detail)
        self.assertEqual(len(detail["segments"]), 4)
        self.assertIsNone(ha.load_run_detail(ARCHIVE, DATE, "no-such-run"))


class SegmentSpanTests(unittest.TestCase):
    def test_spans_are_contiguous_and_end_at_run_end(self):
        detail = ha.load_run_detail(ARCHIVE, DATE, BEST_RUN_ID)
        spans = ha.segment_spans(detail)
        self.assertEqual([s.index for s in spans], [0, 1, 2, 3])
        for a, b in zip(spans, spans[1:]):
            self.assertEqual(a.end_time, b.start_time)
        run_start = parse_iso(detail["run"]["start_time"])
        run_end = run_start.timestamp() + float(detail["run"]["duration_s"])
        self.assertAlmostEqual(spans[-1].end_time.timestamp(), run_end, places=3)
        self.assertEqual(spans[0].start_time, run_start)
        # 已知值核对：seg0 12:18:50, seg1 12:19:40, seg2 12:20:15, seg3 12:20:49
        self.assertEqual(
            [s.start_time.strftime("%H:%M:%S") for s in spans],
            ["12:18:50", "12:19:40", "12:20:15", "12:20:49"],
        )
        self.assertEqual(spans[2].duration_s, 34.0)

    def test_invalid_span_gets_positive_fallback(self):
        detail = {
            "run": {"start_time": "2026-12-15T10:00:00+08:00", "duration_s": 60},
            "segments": [
                {"index": 0, "start_time": "2026-12-15T10:00:00+08:00"},
                {"index": 1, "start_time": "2026-12-15T10:00:00+08:00"},
            ],
        }
        spans = ha.segment_spans(detail)
        self.assertTrue(all(s.duration_s > 0 for s in spans))


class BuildIndexTests(unittest.TestCase):
    def test_build_index_matches_archive(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "heygo"
            import shutil
            shutil.copytree(ARCHIVE / "days", root / "days")
            index = ha.build_index(root)
            self.assertEqual(index["totals"]["days"], 10)
            self.assertEqual(index["totals"]["runs"], 132)
            first = index["days"][0]
            self.assertEqual(first["date"], "2026-12-15")
            self.assertEqual(first["run_count"], 17)
            self.assertEqual(first["detail_runs"], 6)
            self.assertTrue((root / "index.json").exists())


if __name__ == "__main__":
    unittest.main()
