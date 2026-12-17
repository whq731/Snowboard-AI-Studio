"""M1 素材索引单测：文件名时间、元数据优先级、无时区/无时间不猜测、工具缺失降级。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from snowboard import assets as A  # noqa: E402
from snowboard.timeutil import parse_tz_offset  # noqa: E402

CST = parse_tz_offset("+08:00")


class FilenameTests(unittest.TestCase):
    def test_parse_filename(self):
        dt = A.parse_camera_filename("CAM_20261215121850_0001_D.panorama.4K.mp4")
        self.assertEqual(dt.isoformat(), "2026-12-15T12:18:50")
        # Windows 反斜杠路径
        dt2 = A.parse_camera_filename(r"D:\footage\CAM_20261215121850_0001_D.OSV")
        self.assertEqual(dt2.isoformat(), "2026-12-15T12:18:50")
        self.assertIsNone(A.parse_camera_filename("random_video.mp4"))
        self.assertIsNone(A.parse_camera_filename("CAM_20261399999999_0001_D.mp4"))  # 非法日期


class ProbeAssetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _touch(self, name: str) -> Path:
        p = self.dir / name
        p.write_bytes(b"\x00" * 2048)
        return p

    def test_filename_start_with_tools_missing(self):
        p = self._touch("CAM_20261215121830_0001_D.test.mp4")
        with mock.patch.object(A, "run_ffprobe", return_value={}), \
             mock.patch.object(A, "run_exiftool", return_value={}):
            rec = A.probe_asset(p, tz=CST, tz_source="config:+08:00")
        self.assertEqual(rec["start_source"], "filename")
        self.assertEqual(rec["start_local"], "2026-12-15T12:18:30+08:00")
        self.assertEqual(rec["start_utc"], "2026-12-15T04:18:30Z")
        self.assertEqual(rec["tz_source"], "config:+08:00")
        self.assertEqual(rec["uncertainty_ms"], 1000)
        self.assertEqual(rec["kind"], "mp4")
        self.assertTrue(any("ffprobe" in w for w in rec["probe"]["warnings"]))

    def test_metadata_with_timezone_preferred_over_filename(self):
        p = self._touch("CAM_20261215121850_0001_D.mp4")
        ff = {"format": {"duration": "170.0", "tags": {"creation_time": "2026-12-15T04:18:30Z"}},
              "streams": [{"codec_type": "video", "width": 3840, "height": 1920,
                           "avg_frame_rate": "30000/1001", "codec_name": "hevc"}]}
        with mock.patch.object(A, "run_ffprobe", return_value=ff), \
             mock.patch.object(A, "run_exiftool", return_value={}):
            rec = A.probe_asset(p, tz=CST)
        self.assertEqual(rec["start_source"], "metadata")
        self.assertEqual(rec["start_utc"], "2026-12-15T04:18:30Z")
        self.assertEqual(rec["duration_ms"], 170000)
        self.assertAlmostEqual(rec["fps"], 29.97, places=2)
        self.assertEqual((rec["width"], rec["height"]), (3840, 1920))
        # 文件名 12:18:50 与元数据 12:18:30 差 20s → 必须告警，不静默
        self.assertTrue(any("相差" in w for w in rec["probe"]["warnings"]))

    def test_naive_metadata_without_filename_marks_assumed_tz(self):
        p = self._touch("video_only.mp4")
        with mock.patch.object(A, "run_ffprobe", return_value={}), \
             mock.patch.object(A, "run_exiftool", return_value={"CreateDate": "2026:12:15 12:18:30"}):
            rec = A.probe_asset(p, tz=CST, tz_source="config:+08:00")
        self.assertEqual(rec["start_source"], "metadata_naive_tz_assumed")
        self.assertEqual(rec["start_local"], "2026-12-15T12:18:30+08:00")
        self.assertTrue(rec["tz_source"].endswith(":assumed"))
        self.assertTrue(any("无时区" in w for w in rec["probe"]["warnings"]))

    def test_naive_metadata_with_filename_uses_filename(self):
        p = self._touch("CAM_20261215121850_0001_D.mp4")
        with mock.patch.object(A, "run_ffprobe", return_value={}), \
             mock.patch.object(A, "run_exiftool", return_value={"CreateDate": "2026:12:15 12:18:50"}):
            rec = A.probe_asset(p, tz=CST)
        self.assertEqual(rec["start_source"], "filename")
        self.assertEqual(rec["start_local"], "2026-12-15T12:18:50+08:00")
        self.assertFalse(any("相差" in w for w in rec["probe"]["warnings"]))

    def test_no_filename_no_metadata_is_unknown_not_mtime(self):
        p = self._touch("random_clip.mp4")
        before = rec_mtime = p.stat().st_mtime
        with mock.patch.object(A, "run_ffprobe", return_value={}), \
             mock.patch.object(A, "run_exiftool", return_value={}):
            rec = A.probe_asset(p, tz=CST)
        self.assertEqual(rec["start_source"], "unknown")
        self.assertIsNone(rec["start_utc"])
        self.assertIsNone(rec["start_local"])
        self.assertTrue(any("无法确定开拍时间" in w for w in rec["probe"]["warnings"]))
        self.assertEqual(p.stat().st_mtime, before)

    def test_lrf_is_flagged(self):
        p = self._touch("CAM_20261215121850_0001_D.lrf")
        with mock.patch.object(A, "run_ffprobe", return_value={}), \
             mock.patch.object(A, "run_exiftool", return_value={}):
            rec = A.probe_asset(p, tz=CST)
        self.assertEqual(rec["kind"], "lrf")
        self.assertTrue(any("LRF" in w for w in rec["probe"]["warnings"]))

    def test_fingerprint_stable_and_content_based(self):
        p1 = self._touch("a.mp4")
        fp1 = A.file_fingerprint(p1)
        self.assertEqual(fp1, A.file_fingerprint(p1))
        p2 = self.dir / "b.mp4"
        p2.write_bytes(b"\x01" * 2048)
        self.assertNotEqual(fp1, A.file_fingerprint(p2))


class ExifToolDiscoveryTests(unittest.TestCase):
    def test_find_exiftool_returns_path_or_none(self):
        exe = A.find_exiftool()
        if exe:
            self.assertTrue(Path(exe).exists())
        else:
            self.assertIsNone(exe)


if __name__ == "__main__":
    unittest.main()
