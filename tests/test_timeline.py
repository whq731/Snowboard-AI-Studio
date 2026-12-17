"""时间轴引擎单元测试。"""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from snowboard_studio import timeline  # noqa: E402
from snowboard_studio.models import TimelineError, parse_iso  # noqa: E402

CST = timezone(timedelta(hours=8))


class CameraFilenameTests(unittest.TestCase):
    def test_parse_osv_and_mp4_names(self):
        for name in (
            "CAM_20261215121850_0001_D.OSV",
            "CAM_20261215121850_0001_D.panorama.4K.mp4",
            r"D:\footage\2026-12-15\CAM_20261215121850_0001_D.panorama.4K.mp4",
            "/mnt/disk/CAM_20261215121850_0001_D.lrv",
        ):
            dt = timeline.parse_camera_filename(name)
            self.assertIsNotNone(dt, name)
            self.assertEqual(dt, datetime(2026, 12, 15, 12, 18, 50))

    def test_reject_invalid_names(self):
        for name in ("VID_20261215.mp4", "CAM_2026121512185_0001_D.OSV", "random.mp4", "CAM_abcdefghijklmn_0001_D.OSV"):
            self.assertIsNone(timeline.parse_camera_filename(name), name)

    def test_attach_timezone_and_recording_start(self):
        naive = datetime(2026, 12, 15, 12, 18, 50)
        self.assertEqual(timeline.attach_timezone(naive).utcoffset(), timedelta(hours=8))
        self.assertEqual(timeline.attach_timezone(naive, 0.0).utcoffset(), timedelta(0))
        aw = timeline.attach_timezone(naive)
        self.assertIs(timeline.attach_timezone(aw), aw)  # 已有 tz 原样返回

        rs = timeline.source_recording_start("CAM_20261215121850_0001_D.panorama.4K.mp4")
        self.assertEqual(rs, datetime(2026, 12, 15, 12, 18, 50, tzinfo=CST))

    def test_source_recording_start_raises_on_bad_name(self):
        with self.assertRaises(TimelineError):
            timeline.source_recording_start("not_a_camera_file.mp4")


class TimelineFormulaTests(unittest.TestCase):
    def setUp(self):
        self.rs = datetime(2026, 12, 15, 12, 18, 50, tzinfo=CST)

    def test_video_seconds_for_without_offset(self):
        t = datetime(2026, 12, 15, 12, 19, 40, tzinfo=CST)
        self.assertEqual(timeline.video_seconds_for(t, self.rs), 50.0)

    def test_offset_shifts_mapping_later(self):
        # 相机比 Heygo 快 7 秒 → 同一 Heygo 事件在视频里晚 7 秒出现
        t = datetime(2026, 12, 15, 12, 19, 40, tzinfo=CST)
        self.assertEqual(timeline.video_seconds_for(t, self.rs, 7.0), 57.0)

    def test_roundtrip_heygo_time_at(self):
        t = datetime(2026, 12, 15, 12, 20, 15, tzinfo=CST)
        v = timeline.video_seconds_for(t, self.rs, -3.5)
        self.assertEqual(timeline.heygo_time_at(v, self.rs, -3.5), t)

    def test_requires_timezone_aware(self):
        naive = datetime(2026, 12, 15, 12, 19, 40)
        with self.assertRaises(TimelineError):
            timeline.video_seconds_for(naive, self.rs)

    def test_compute_clock_offset(self):
        # 视频里锚点出现在 32s，Heygo 记的是 12:18:57（比开拍晚 7 秒）→ offset = 32 - 7 = 25
        offset = timeline.compute_clock_offset(
            self.rs, 32.0, datetime(2026, 12, 15, 12, 18, 57, tzinfo=CST)
        )
        self.assertEqual(offset, 25.0)
        # 用反推的 offset 再映射，锚点应正好落在 32s
        v = timeline.video_seconds_for(datetime(2026, 12, 15, 12, 18, 57, tzinfo=CST), self.rs, offset)
        self.assertEqual(v, 32.0)

    def test_iso_roundtrip_with_parse_iso(self):
        dt = parse_iso("2026-12-15T12:18:50+08:00")
        self.assertEqual(dt, self.rs)
        z = parse_iso("2026-12-15T04:18:50Z")
        self.assertEqual(z, self.rs)

    def test_format_hms(self):
        self.assertEqual(timeline.format_hms(0), "0:00:00.00")
        self.assertEqual(timeline.format_hms(85.0), "0:01:25.00")
        self.assertEqual(timeline.format_hms(-1.5), "-0:00:01.50")
        self.assertEqual(timeline.format_hms(3661.256), "1:01:01.26")


class MapSpanTests(unittest.TestCase):
    def setUp(self):
        self.rs = datetime(2026, 12, 15, 12, 18, 50, tzinfo=CST)

    def test_normal_span(self):
        s, e, w = timeline.map_span_to_clip(
            datetime(2026, 12, 15, 12, 19, 40, tzinfo=CST),
            datetime(2026, 12, 15, 12, 20, 15, tzinfo=CST),
            self.rs,
        )
        self.assertEqual((s, e), (50.0, 85.0))
        self.assertEqual(w, [])

    def test_clamp_start_before_recording(self):
        s, e, w = timeline.map_span_to_clip(
            datetime(2026, 12, 15, 12, 18, 30, tzinfo=CST),
            datetime(2026, 12, 15, 12, 19, 10, tzinfo=CST),
            self.rs,
        )
        self.assertEqual((s, e), (0.0, 20.0))
        self.assertEqual(len(w), 1)
        self.assertIn("早于视频开拍", w[0])

    def test_clamp_end_to_source_duration(self):
        s, e, w = timeline.map_span_to_clip(
            datetime(2026, 12, 15, 12, 19, 40, tzinfo=CST),
            datetime(2026, 12, 15, 12, 20, 15, tzinfo=CST),
            self.rs,
            source_duration_s=70.0,
        )
        self.assertEqual((s, e), (50.0, 70.0))
        self.assertEqual(w, [])

    def test_start_beyond_duration_warns_and_raises(self):
        with self.assertRaises(TimelineError):
            timeline.map_span_to_clip(
                datetime(2026, 12, 15, 12, 19, 40, tzinfo=CST),
                datetime(2026, 12, 15, 12, 20, 15, tzinfo=CST),
                self.rs,
                source_duration_s=30.0,
            )

    def test_zero_length_raises(self):
        t = datetime(2026, 12, 15, 12, 19, 40, tzinfo=CST)
        with self.assertRaises(TimelineError):
            timeline.map_span_to_clip(t, t, self.rs)


if __name__ == "__main__":
    unittest.main()
