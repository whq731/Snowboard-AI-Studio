"""端到端渲染测试：合成小素材 → 真实 ffmpeg 裁剪 + HUD + 拼接。

没有 ffmpeg（或缺少 libx264 / subtitles 滤镜）时自动跳过，不阻塞其它单测。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from snowboard_studio import demo, ffmpeg_cmd, heygo_archive as ha, manifest as mf  # noqa: E402
from snowboard_studio import render, selector, timeline  # noqa: E402

ARCHIVE = ROOT / "data" / "heygo"
DATE = "2026-12-15"
CST = timezone(timedelta(hours=8))
FFMPEG = shutil.which("ffmpeg")


def _ffmpeg_ready() -> bool:
    if not FFMPEG:
        return False
    if ffmpeg_cmd.has_subtitles_filter(FFMPEG) is not True:
        return False
    return True


@unittest.skipUnless(_ffmpeg_ready(), "需要带 libx264 + subtitles(libass) 的 ffmpeg")
class EndToEndRenderTests(unittest.TestCase):
    """用 130 秒 320x180 的合成素材覆盖第 7 趟的 s01[50,85] 与 s02[85,119]。"""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._td.name)
        cls.source = demo.make_test_video(
            cls.tmp / demo.DEMO_SOURCE_NAME,
            duration_s=130.0, width=320, height=180, fps=8, ffmpeg=FFMPEG,
        )
        day = ha.load_day(ARCHIVE, DATE)
        cls.heygo_run = ha.run_at_index(day, 7)
        cls.detail = ha.load_run_detail(ARCHIVE, DATE, cls.heygo_run["run_id"])
        cls.recording_start = timeline.source_recording_start(str(cls.source))

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def _manifest(self, **criteria_kwargs) -> dict:
        kwargs = dict(mode="highlights", min_iq=100, min_duration_s=30.0, max_clips=2)
        kwargs.update(criteria_kwargs)
        return mf.build_manifest(
            date=DATE, run=self.heygo_run, run_index=7, detail=self.detail,
            source_path=str(self.source),
            recording_start=self.recording_start,
            criteria=selector.SelectionCriteria(**kwargs),
            source_duration_s=130.0,
        )

    def test_source_recording_start_from_filename(self):
        self.assertEqual(
            self.recording_start, datetime(2026, 12, 15, 12, 18, 50, tzinfo=CST)
        )

    def test_render_two_clips_with_hud_and_concat(self):
        m = self._manifest()
        self.assertEqual([c["segment_index"] for c in m["clips"]], [2, 1])
        out = self.tmp / "out_two.mp4"
        work = self.tmp / "work_two"
        res = render.render_manifest(
            m, out, ffmpeg=FFMPEG, workdir=work, keep_temp=True,
            crf=30, preset="ultrafast", hud_font="Arial",
        )
        self.assertTrue(out.exists())
        self.assertGreater(out.stat().st_size, 1000)
        self.assertEqual(res.clips, 2)
        self.assertAlmostEqual(res.duration_s, 69.0, places=2)
        # 中间产物：每段视频 + ass + concat 列表
        self.assertTrue((work / "clip_00.mp4").exists())
        self.assertTrue((work / "clip_01.mp4").exists())
        self.assertTrue((work / "hud_00.ass").exists())
        self.assertTrue((work / "concat.txt").exists())
        ass0 = (work / "hud_00.ass").read_text(encoding="utf-8")
        self.assertIn("IQ 117", ass0)
        # 输出时长约等于预期（允许编码帧对齐误差）
        dur = ffmpeg_cmd.probe_duration(out, ffmpeg=FFMPEG)
        self.assertIsNotNone(dur)
        self.assertAlmostEqual(dur, 69.0, delta=1.5)

    def test_render_without_hud(self):
        m = self._manifest(max_clips=1, min_duration_s=30.0)
        out = self.tmp / "out_nohud.mp4"
        res = render.render_manifest(
            m, out, ffmpeg=FFMPEG, hud_enabled=False, preset="ultrafast", crf=30
        )
        self.assertTrue(out.exists())
        self.assertNotIn("-vf", res.commands[0])
        dur = ffmpeg_cmd.probe_duration(out, ffmpeg=FFMPEG)
        self.assertAlmostEqual(dur, 34.0, delta=1.5)

    def test_relative_source_resolved_from_manifest_dir(self):
        m = self._manifest(max_clips=1)
        # 把清单里的 source 改成相对文件名，模拟用户把 manifest 和视频放同一目录
        m["clips"][0]["source"] = self.source.name
        m["source"]["path"] = self.source.name
        out = self.tmp / "out_rel.mp4"
        res = render.render_manifest(
            m, out, ffmpeg=FFMPEG, preset="ultrafast", crf=30,
            manifest_path=self.tmp / "manifest_rel.json",
        )
        self.assertTrue(out.exists())
        self.assertEqual(res.clips, 1)


if __name__ == "__main__":
    unittest.main()
