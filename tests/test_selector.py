"""确定性选片规则单元测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from snowboard_studio import heygo_archive as ha  # noqa: E402
from snowboard_studio import selector  # noqa: E402

ARCHIVE = ROOT / "data" / "heygo"
DATE = "2026-12-15"
BEST_RUN_ID = "073ed983-c281-702f-eb52-784554f49fd8"


def _load_run7():
    day = ha.load_day(ARCHIVE, DATE)
    run = ha.run_at_index(day, 7)
    detail = ha.load_run_detail(ARCHIVE, DATE, run["run_id"])
    return run, detail


def _segment_candidates():
    run, detail = _load_run7()
    return selector.candidates_for_run(run, 7, detail)


class CandidateTests(unittest.TestCase):
    def test_segments_expand_to_candidates(self):
        cands = _segment_candidates()
        self.assertEqual(len(cands), 4)
        self.assertEqual([c.segment_index for c in cands], [0, 1, 2, 3])
        self.assertTrue(all(c.level == "segment" for c in cands))
        self.assertTrue(all(c.run_index == 7 for c in cands))
        self.assertEqual([c.iq for c in cands], [92, 110, 117, 109])
        self.assertEqual([round(c.duration_s, 2) for c in cands], [50.0, 35.0, 34.0, 38.36])

    def test_segment_telemetry_only_real_fields(self):
        c = _segment_candidates()[2]
        tel = c.telemetry
        self.assertEqual(tel["iq"], 117)
        self.assertEqual(tel["max_edge_angle_deg"], 41.4)
        self.assertEqual(tel["max_speed_kmh"], 36.1)
        self.assertEqual(tel["turn_count"], 11)
        self.assertEqual(tel["tempo_turns_per_min"], 19.32)
        self.assertEqual(tel["technique"], "skidding")
        self.assertEqual(tel["session_iq"], 117)
        self.assertEqual(tel["session_turn_count"], 45)
        self.assertEqual(set(tel["iq_dimensions"].keys()), {"timing", "pressure", "flow", "consistency"})
        # 不存在虚构的时序/实时字段
        for fake in ("edge_angle_series", "speed_series", "turns", "samples"):
            self.assertNotIn(fake, tel)

    def test_run_fallback_when_no_detail(self):
        day = ha.load_day(ARCHIVE, DATE)
        run = ha.run_at_index(day, 7)  # 无明细时
        cands = selector.candidates_for_run(run, 7, None)
        self.assertEqual(len(cands), 1)
        c = cands[0]
        self.assertEqual(c.level, "run")
        self.assertEqual(c.segment_index, -1)
        self.assertEqual(c.iq, 117)
        self.assertAlmostEqual(c.duration_s, 157.36, places=2)
        self.assertIsNone(c.telemetry["technique"])


class SelectTests(unittest.TestCase):
    def test_highlights_default_picks_by_iq_desc(self):
        cands = _segment_candidates()
        sel = selector.select(cands, selector.SelectionCriteria(mode="highlights", min_iq=100, max_clips=4))
        # s01(110) score=112.39 > s03(109) score=112.28
        self.assertEqual([c.segment_index for c in sel], [2, 1, 3])
        self.assertTrue(all(c.reason.startswith("highlights:") for c in sel))

    def test_highlights_unaffected_by_diagnosis_presence(self):
        cands = _segment_candidates()
        sel = selector.select(cands, selector.SelectionCriteria(mode="highlights", min_iq=100, max_clips=4))
        by_idx = {c.segment_index: c for c in cands}
        # s00 有 diagnosis(0.71) 但 IQ 92 被过滤；s01 有 diagnosis 但分数不应超过 IQ117 的 s02
        self.assertNotIn(0, [c.segment_index for c in sel])
        self.assertLess(by_idx[1].score, by_idx[2].score)
        self.assertLess(by_idx[1].score, 200)

    def test_min_iq_and_duration_filters(self):
        cands = _segment_candidates()
        sel = selector.select(cands, selector.SelectionCriteria(mode="highlights", min_iq=115, max_clips=4))
        self.assertEqual([c.segment_index for c in sel], [2])
        # 时长下限 36s → 只剩 50s 与 38.36s
        sel = selector.select(cands, selector.SelectionCriteria(mode="highlights", min_iq=0, min_duration_s=36.0, max_clips=4))
        self.assertEqual(sorted(c.segment_index for c in sel), [0, 3])

    def test_max_clips_truncates(self):
        cands = _segment_candidates()
        sel = selector.select(cands, selector.SelectionCriteria(mode="highlights", min_iq=0, max_clips=2))
        self.assertEqual(len(sel), 2)

    def test_chronological_sort(self):
        cands = _segment_candidates()
        sel = selector.select(cands, selector.SelectionCriteria(mode="highlights", min_iq=0, max_clips=4, sort="chronological"))
        self.assertEqual([c.segment_index for c in sel], [0, 1, 2, 3])

    def test_diagnosis_mode_only_with_diagnosis(self):
        cands = _segment_candidates()
        sel = selector.select(cands, selector.SelectionCriteria(mode="diagnosis", min_iq=0, max_clips=4))
        # 只有 s00/s01 有 diagnosis；s00 ratio 0.71 → 排前
        self.assertEqual([c.segment_index for c in sel], [0, 1])
        self.assertTrue(sel[0].reason.startswith("diagnosis:issue_closure_asymmetry"))
        self.assertGreater(sel[0].score, sel[1].score)

    def test_diagnosis_issue_filter(self):
        cands = _segment_candidates()
        sel = selector.select(
            cands, selector.SelectionCriteria(mode="diagnosis", min_iq=0, issue_id="issue_kicking_back_foot")
        )
        self.assertEqual([c.segment_index for c in sel], [1])

    def test_empty_result_when_nothing_passes(self):
        cands = _segment_candidates()
        sel = selector.select(cands, selector.SelectionCriteria(mode="highlights", min_iq=999))
        self.assertEqual(sel, [])

    def test_select_is_deterministic(self):
        a = selector.select(_segment_candidates(), selector.SelectionCriteria())
        b = selector.select(_segment_candidates(), selector.SelectionCriteria())
        self.assertEqual([c.segment_index for c in a], [c.segment_index for c in b])
        self.assertEqual([c.score for c in a], [c.score for c in b])

    def test_criteria_validation(self):
        with self.assertRaises(ValueError):
            selector.SelectionCriteria(mode="nope").validate()
        with self.assertRaises(ValueError):
            selector.SelectionCriteria(sort="nope").validate()
        with self.assertRaises(ValueError):
            selector.SelectionCriteria(max_clips=0).validate()
        with self.assertRaises(ValueError):
            selector.SelectionCriteria(min_duration_s=-1).validate()

    def test_build_candidates_mixed_details(self):
        day = ha.load_day(ARCHIVE, DATE)
        runs = ha.chronological_runs(day)
        details = {r["run_id"]: ha.load_run_detail(ARCHIVE, DATE, r["run_id"]) for r in runs}
        cands = selector.build_candidates(runs, details)
        levels = {c.level for c in cands}
        self.assertEqual(levels, {"segment", "run"})
        # 6 趟有明细：6 趟的分段总数 + 11 趟整趟回退
        n_segments = sum(len(d["segments"]) for d in details.values() if d)
        self.assertEqual(len(cands), n_segments + (len(runs) - 6))


if __name__ == "__main__":
    unittest.main()
