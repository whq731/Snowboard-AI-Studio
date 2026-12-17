"""M1 SQLite 目录与归档入库单测。"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from snowboard import db as db_mod  # noqa: E402
from snowboard import ingest as ingest_mod  # noqa: E402
from snowboard.errors import ArchiveError  # noqa: E402
from snowboard.paths import DEFAULT_RAW_ROOT, LEGACY_ARCHIVE_ROOT  # noqa: E402

RUN7 = "073ed983-c281-702f-eb52-784554f49fd8"


class RawArchiveTests(unittest.TestCase):
    def test_migrate_legacy_archive_creates_new_layout(self):
        with tempfile.TemporaryDirectory() as td:
            raw = Path(td) / "raw_heygo"
            created = ingest_mod.migrate_legacy_archive(LEGACY_ARCHIVE_ROOT, raw)
            self.assertTrue(created)
            self.assertTrue((raw / "2026-12-15" / "day.json").exists())
            self.assertTrue((raw / "2026-12-15" / "runs" / f"{RUN7}.json").exists())
            # 字节级不变
            self.assertEqual(
                (raw / "2026-12-15" / "day.json").read_bytes(),
                (LEGACY_ARCHIVE_ROOT / "days" / "2026-12-15.json").read_bytes(),
            )
            # 幂等：再跑一次不重复创建
            self.assertEqual(ingest_mod.migrate_legacy_archive(LEGACY_ARCHIVE_ROOT, raw), [])

    def test_repo_raw_archive_covers_11_days(self):
        days = ingest_mod.list_raw_days(DEFAULT_RAW_ROOT)
        self.assertEqual(len(days), 11)
        self.assertIn("2026-12-15", days)
        self.assertIn("2026-12-17", days)


class IngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "catalog.sqlite"
        self.conn = db_mod.connect(self.db_path)
        db_mod.init_db(self.conn, now_iso="2026-12-17T00:00:00Z")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_ingest_all_days(self):
        summaries = ingest_mod.ingest_all(self.conn, DEFAULT_RAW_ROOT)
        self.assertEqual(len(summaries), 11)
        self.assertEqual(sum(s["runs"] for s in summaries), 147)
        self.assertEqual(sum(s["details"] for s in summaries), 21)
        self.assertEqual(sum(s["segments"] for s in summaries), 60)
        cnt = self.conn.execute("SELECT COUNT(*) AS c FROM run WHERE has_detail = 1").fetchone()
        self.assertEqual(cnt["c"], 21)

    def test_run7_segments_and_boundaries(self):
        ingest_mod.ingest_day(self.conn, DEFAULT_RAW_ROOT, "2026-12-15")
        run = self.conn.execute("SELECT * FROM run WHERE run_id = ?", (RUN7,)).fetchone()
        self.assertEqual(run["run_index"], 7)
        self.assertEqual(run["iq"], 117)
        self.assertEqual(run["score_version"], "unknown")
        self.assertEqual(run["duration_ms"], 157360)
        segs = self.conn.execute(
            "SELECT * FROM segment WHERE run_id = ? ORDER BY idx", (RUN7,)
        ).fetchall()
        self.assertEqual([s["idx"] for s in segs], [0, 1, 2, 3])
        # 推算结束：下一段开始；末段 = 趟开始 + 157.36s
        self.assertTrue(segs[0]["end_local_inferred"].startswith("2026-12-15T12:19:40"))
        self.assertTrue(segs[1]["end_local_inferred"].startswith("2026-12-15T12:20:15"))
        self.assertTrue(segs[2]["end_local_inferred"].startswith("2026-12-15T12:20:49"))
        self.assertTrue(segs[3]["end_local_inferred"].startswith("2026-12-15T12:21:27.36"))
        self.assertEqual(segs[0]["boundary_source"], "next_segment_start")
        self.assertEqual(segs[3]["boundary_source"], "run_end_inferred")
        m2 = json.loads(segs[2]["metrics_json"])
        self.assertEqual(m2["iq"], 117)
        self.assertEqual(m2["max_edge_angle_deg"], 41.4)
        self.assertEqual(m2["max_speed_kmh"], 36.1)
        self.assertEqual(m2["turn_count"], 11)
        self.assertIsNone(segs[2]["diagnosis_json"])
        self.assertIsNotNone(segs[1]["diagnosis_json"])
        self.assertIsNotNone(segs[1]["highlight_json"])

    def test_reingest_is_idempotent(self):
        ingest_mod.ingest_day(self.conn, DEFAULT_RAW_ROOT, "2026-12-15")
        ingest_mod.ingest_day(self.conn, DEFAULT_RAW_ROOT, "2026-12-15")
        runs = self.conn.execute("SELECT COUNT(*) AS c FROM run").fetchone()["c"]
        segs = self.conn.execute("SELECT COUNT(*) AS c FROM segment").fetchone()["c"]
        self.assertEqual(runs, 17)
        self.assertEqual(segs, 21)

    def test_naive_run_time_is_rejected_not_guessed(self):
        with tempfile.TemporaryDirectory() as td:
            raw = Path(td)
            (raw / "2026-12-16").mkdir(parents=True)
            day = {
                "date": "2026-12-16", "run_count": 1,
                "runs": [{
                    "run_id": "x1", "start_time": "2026-12-16T10:00:00",  # 无时区
                    "duration_s": 10.0, "iq": 100,
                }],
            }
            (raw / "2026-12-16" / "day.json").write_text(json.dumps(day), encoding="utf-8")
            with self.assertRaises(ArchiveError):
                ingest_mod.ingest_day(self.conn, raw, "2026-12-16")

    def test_infer_segments_provided_end_time_wins(self):
        run = {"start_time": "2026-12-15T12:00:00+08:00", "duration_s": 100.0}
        segs = [
            {"index": 0, "start_time": "2026-12-15T12:00:00+08:00", "end_time": "2026-12-15T12:00:40+08:00"},
            {"index": 1, "start_time": "2026-12-15T12:00:40+08:00"},
            {"index": 2, "start_time": "2026-12-15T12:01:10+08:00"},
        ]
        got = ingest_mod.infer_segments(run, segs)
        self.assertEqual([g["boundary_source"] for g in got],
                         ["provided", "next_segment_start", "run_end_inferred"])
        self.assertEqual(got[0]["end"].isoformat(), "2026-12-15T12:00:40+08:00")
        self.assertEqual(got[2]["end"].isoformat(), "2026-12-15T12:01:40+08:00")


if __name__ == "__main__":
    unittest.main()
