"""剪辑清单生成与校验单元测试。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from snowboard_studio import heygo_archive as ha  # noqa: E402
from snowboard_studio import manifest as mf  # noqa: E402
from snowboard_studio import selector  # noqa: E402
from snowboard_studio.models import ManifestError  # noqa: E402

ARCHIVE = ROOT / "data" / "heygo"
DATE = "2026-12-15"
SOURCE_NAME = "CAM_20261215121850_0001_D.panorama.4K.mp4"
CST = timezone(timedelta(hours=8))
RECORDING_START = datetime(2026, 12, 15, 12, 18, 50, tzinfo=CST)


def _build(**overrides):
    day = ha.load_day(ARCHIVE, DATE)
    run = ha.run_at_index(day, 7)
    detail = ha.load_run_detail(ARCHIVE, DATE, run["run_id"])
    kwargs = dict(
        date=DATE,
        run=run,
        run_index=7,
        detail=detail,
        source_path=SOURCE_NAME,
        recording_start=RECORDING_START,
        criteria=selector.SelectionCriteria(),
        clock_offset_s=0.0,
        source_duration_s=170.0,
    )
    kwargs.update(overrides)
    return mf.build_manifest(**kwargs)


class BuildManifestTests(unittest.TestCase):
    def test_manifest_is_valid_and_matches_timeline(self):
        m = _build()
        self.assertEqual(mf.validate_manifest(m), [])
        self.assertEqual(m["manifest_version"], 1)
        self.assertEqual(m["date"], DATE)
        self.assertEqual(m["source"]["recording_start"], "2026-12-15T12:18:50+08:00")
        self.assertEqual(m["source"]["duration_s"], 170.0)
        self.assertEqual(m["selection"]["mode"], "highlights")
        self.assertEqual([c["clip_id"] for c in m["clips"]], [
            "2026-12-15-r07-s02", "2026-12-15-r07-s01", "2026-12-15-r07-s03",
        ])
        s02 = m["clips"][0]
        # 12:20:15 → 12:20:49 相对开拍 85s → 119s
        self.assertEqual((s02["clip_start_s"], s02["clip_end_s"]), (85.0, 119.0))
        self.assertEqual(s02["duration_s"], 34.0)
        self.assertEqual(s02["source"], SOURCE_NAME)
        self.assertEqual(s02["telemetry"]["iq"], 117)
        self.assertEqual(s02["level"], "segment")
        self.assertEqual(s02["run_index"], 7)
        self.assertIsInstance(s02["highlight"], dict)

    def test_diagnosis_manifest(self):
        m = _build(criteria=selector.SelectionCriteria(mode="diagnosis", min_iq=0, max_clips=4))
        self.assertEqual([c["segment_index"] for c in m["clips"]], [0, 1])
        s00 = m["clips"][0]
        self.assertEqual(s00["diagnosis"]["issue_id"], "issue_closure_asymmetry")
        self.assertEqual((s00["clip_start_s"], s00["clip_end_s"]), (0.0, 50.0))

    def test_clock_offset_shifts_clip_bounds(self):
        m = _build(clock_offset_s=10.0)
        s02 = [c for c in m["clips"] if c["segment_index"] == 2][0]
        self.assertEqual((s02["clip_start_s"], s02["clip_end_s"]), (95.0, 129.0))
        self.assertEqual(s02["clock_offset_s"], 10.0)

    def test_clamping_to_source_duration(self):
        # 素材只有 130 秒：s03 的 [119, 157.36] 被夹到 [119, 130]，s02 不受影响
        m = _build(source_duration_s=130.0)
        s03 = [c for c in m["clips"] if c["segment_index"] == 3][0]
        self.assertEqual((s03["clip_start_s"], s03["clip_end_s"]), (119.0, 130.0))
        self.assertEqual(m["warnings"], [])

    def test_negative_start_produces_warning(self):
        # 开拍时间晚于第 1 段 → s00 起点为负，被夹到 0 并记 warning
        late = datetime(2026, 12, 15, 12, 19, 10, tzinfo=CST)  # 12:18:50 之后 20 秒
        m = _build(criteria=selector.SelectionCriteria(mode="diagnosis", min_iq=0), recording_start=late)
        s00 = [c for c in m["clips"] if c["segment_index"] == 0][0]
        self.assertEqual(s00["clip_start_s"], 0.0)
        self.assertEqual(s00["clip_end_s"], 30.0)
        self.assertTrue(any("早于视频开拍" in w for w in m["warnings"]))

    def test_no_candidates_raises(self):
        with self.assertRaises(ManifestError):
            _build(criteria=selector.SelectionCriteria(mode="highlights", min_iq=999))

    def test_run_fallback_without_detail(self):
        day = ha.load_day(ARCHIVE, DATE)
        run = ha.run_at_index(day, 7)
        m = _build(detail=None)
        self.assertEqual(len(m["clips"]), 1)
        c = m["clips"][0]
        self.assertEqual(c["clip_id"], "2026-12-15-r07-run")
        self.assertEqual(c["level"], "run")
        self.assertEqual((c["clip_start_s"], c["clip_end_s"]), (0.0, 157.36))


class ValidateManifestTests(unittest.TestCase):
    def test_validate_errors(self):
        self.assertIn("清单顶层必须是 JSON 对象", mf.validate_manifest([]))
        m = _build()
        bad = json.loads(json.dumps(m))
        bad["manifest_version"] = 2
        self.assertTrue(any("manifest_version" in e for e in mf.validate_manifest(bad)))

        bad = json.loads(json.dumps(m))
        bad["clips"] = []
        self.assertTrue(any("clips" in e for e in mf.validate_manifest(bad)))

        bad = json.loads(json.dumps(m))
        bad["clips"][0]["clip_start_s"] = -5
        self.assertTrue(any("不能为负" in e for e in mf.validate_manifest(bad)))

        bad = json.loads(json.dumps(m))
        bad["clips"][0]["clip_end_s"] = bad["clips"][0]["clip_start_s"]
        self.assertTrue(any("必须大于" in e for e in mf.validate_manifest(bad)))

        bad = json.loads(json.dumps(m))
        del bad["clips"][0]["telemetry"]
        self.assertTrue(any("telemetry" in e for e in mf.validate_manifest(bad)))

        bad = json.loads(json.dumps(m))
        bad["source"] = {}
        self.assertTrue(any("source.path" in e for e in mf.validate_manifest(bad)))

    def test_write_and_load_roundtrip(self):
        m = _build()
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sub" / "manifest.json"
            mf.write_manifest(m, p)
            self.assertTrue(p.exists())
            loaded = mf.load_manifest(p)
            self.assertEqual(loaded, m)

    def test_load_rejects_bad_json_and_missing(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.json"
            p.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ManifestError):
                mf.load_manifest(p)
            with self.assertRaises(ManifestError):
                mf.load_manifest(Path(td) / "missing.json")
            p2 = Path(td) / "bad_schema.json"
            p2.write_text(json.dumps({"manifest_version": 1, "clips": []}), encoding="utf-8")
            with self.assertRaises(ManifestError):
                mf.load_manifest(p2)


if __name__ == "__main__":
    unittest.main()
