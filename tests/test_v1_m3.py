"""M3 单测：复盘报告/海报、片头片尾卡、慢放、人工调整、渲染缓存键。"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from snowboard import db as db_mod  # noqa: E402
from snowboard import hud  # noqa: E402
from snowboard import ingest as ingest_mod  # noqa: E402
from snowboard import recap as recap_mod  # noqa: E402
from snowboard.config import get_preset, load_config  # noqa: E402
from snowboard.edl import (  # noqa: E402
    build_edl, recompute_timeline, validate_edl,
)
from snowboard.paths import DEFAULT_RAW_ROOT  # noqa: E402
from snowboard.render import render_cache_key, render_edl  # noqa: E402
from snowboard.sync import AssetWindow, Calibration  # noqa: E402
from snowboard.timeutil import iso_utc, parse_aware  # noqa: E402

try:
    from PIL import Image  # noqa: F401
    HAS_PIL = True
except ImportError:  # pragma: no cover
    HAS_PIL = False

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
CAM = parse_aware("2026-12-15T12:18:30+08:00")
ASSET = AssetWindow(asset_id="ast_demo", path=None, camera_start=CAM, duration_ms=180000, kind="mp4")


def _calib() -> Calibration:
    return Calibration(offset_ms=0.0, drift=0.0, residual_ms=0.0, confidence="high",
                       ref_camera_utc=iso_utc(CAM), anchors=[])


class _Base(unittest.TestCase):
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


class RecapTests(_Base):
    def test_recap_facts_from_archive(self):
        r = recap_mod.build_recap(self.conn, "2026-12-15")
        f = r["facts"]
        self.assertEqual(f["run_count"], 17)
        self.assertAlmostEqual(f["total_distance_km"], 15.42, places=2)
        self.assertEqual(f["best_iq"], 117)
        self.assertEqual(f["max_speed_kmh"], 44.6)
        self.assertEqual(f["max_edge_angle_deg"], 53.9)
        self.assertEqual(f["total_turn_count"], 633)
        self.assertEqual(f["score_versions"], ["unknown"])
        self.assertEqual(len(r["trend"]), 11)
        self.assertEqual(r["trend"][-1]["date"], "2026-12-17")
        self.assertTrue(r["highlights"])
        titles = [d["title"] for d in r["diagnoses"]]
        self.assertIn("弯形不对称-闭合与开放", titles)
        self.assertTrue(r["training_focus"])
        self.assertTrue(any("模板" in d or "score_version" in d for d in r["disclaimers"]))

    def test_report_markdown_sections_and_caveats(self):
        r = recap_mod.build_recap(self.conn, "2026-12-15")
        md = recap_mod.build_report_md(r)
        for needle in ("# 2026-12-15 雪日复盘报告", "## 1. 雪日概览", "## 2. 每趟明细",
                       "## 3. 技术亮点", "## 4. 诊断与待改善", "## 5. 训练重点",
                       "## 6. 历史趋势", "## 7. 数据口径与限制",
                       "score_version=unknown", "模板建议", "0 次 LLM 调用"):
            self.assertIn(needle, md)
        self.assertIn("第 7 趟" if "第 7 趟" in md else "| 7 |", md)

    @unittest.skipUnless(HAS_PIL, "需要 Pillow")
    def test_poster_size_and_photo_replacement_only_changes_photo_area(self):
        r = recap_mod.build_recap(self.conn, "2026-12-15")
        out1 = Path(self.tmp.name) / "p1.png"
        out2 = Path(self.tmp.name) / "p2.png"
        recap_mod.render_poster(r, out1)
        # 生成一张测试照片
        photo = Path(self.tmp.name) / "photo.jpg"
        img = Image.new("RGB", (800, 600), (200, 60, 40))
        img.save(photo, "JPEG")
        recap_mod.render_poster(r, out2, photo=photo)
        a = Image.open(out1).convert("RGB")
        b = Image.open(out2).convert("RGB")
        self.assertEqual(a.size, (1080, 1920))
        self.assertEqual(b.size, (1080, 1920))
        x1, y1, x2, y2 = recap_mod.PHOTO_RECT
        # 照片区外完全一致
        for box in ((0, 0, 1080, y1), (0, y2, 1080, 1920), (0, y1, x1, y2), (x2, y1, 1080, y2)):
            if box[2] > box[0] and box[3] > box[1]:
                self.assertEqual(a.crop(box).tobytes(), b.crop(box).tobytes(),
                                 f"照片区外像素被改变：{box}")
        # 照片区内部确实变了
        self.assertNotEqual(a.crop((x1 + 40, y1 + 40, x2 - 40, y2 - 40)).tobytes(),
                            b.crop((x1 + 40, y1 + 40, x2 - 40, y2 - 40)).tobytes())

    @unittest.skipUnless(HAS_PIL, "需要 Pillow")
    def test_write_recap_creates_all_artifacts(self):
        out_dir = Path(self.tmp.name) / "recap_out"
        r = recap_mod.write_recap(self.conn, "2026-12-15", out_dir)
        for k in ("json", "report_md", "poster_png"):
            self.assertTrue(Path(r["artifacts"][k]).exists(), k)
        with Image.open(r["artifacts"]["poster_png"]) as im:
            self.assertEqual(im.size, (1080, 1920))


class EdlM3Tests(_Base):
    def test_review_preset_chronological_slowmo(self):
        p = get_preset(self.cfg, "review_90s")
        self.assertEqual(p["sort"], "chronological")
        edl = build_edl(self.conn, date="2026-12-15", preset_name="review_90s", cfg=self.cfg,
                        run_index=7, calibration=_calib(), assets=[ASSET], playback_rate=0.5)
        self.assertEqual(validate_edl(edl), [])
        self.assertEqual([c["segment_index"] for c in edl["clips"]], [0, 1, 2, 3])
        self.assertAlmostEqual(edl["selection"]["achieved_duration_s"], 90.0, places=2)
        self.assertEqual(edl["clips"][0]["timeline_in_s"], 0.0)
        self.assertEqual(edl["clips"][1]["timeline_in_s"], 25.0)
        self.assertTrue(all(c["playback_rate"] == 0.5 for c in edl["clips"]))
        # 0.5 倍速：25s 成片时长只需 12.5s 源素材
        c0 = edl["clips"][0]
        self.assertAlmostEqual(c0["source_out_s"] - c0["source_in_s"], 12.5, places=2)
        self.assertEqual(edl["selection"]["sort"], "chronological")

    def test_invalid_rate_rejected(self):
        from snowboard.errors import EdlError

        with self.assertRaises(EdlError):
            build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                      run_index=7, calibration=_calib(), assets=[ASSET], playback_rate=0.2)

    def test_recompute_timeline_after_adjust(self):
        edl = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                        run_index=7, calibration=_calib(), assets=[ASSET])
        edl["clips"][0]["source_out_s"] = edl["clips"][0]["source_in_s"] + 6.0
        edl["clips"][1], edl["clips"][2] = edl["clips"][2], edl["clips"][1]
        recompute_timeline(edl)
        self.assertEqual(validate_edl(edl), [])
        self.assertEqual([c["timeline_in_s"] for c in edl["clips"]], [0.0, 6.0, 16.0])
        self.assertEqual(edl["selection"]["achieved_duration_s"], 26.0)

    def test_lrf_proxy_duplicate_not_conflict_and_prefer_proxy(self):
        lrf = AssetWindow("ast_lrf", None, CAM, 180000, "lrf")
        main = AssetWindow("ast_main", None, CAM, 180000, "mp4")
        # 默认成片：剔除与主素材重叠的 LRF，不再报重复冲突
        edl = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                        run_index=7, calibration=_calib(), assets=[lrf, main])
        self.assertTrue(edl["clips"])
        self.assertTrue(all(c["asset_id"] == "ast_main" for c in edl["clips"]))
        # 预览模式：优先用 LRF
        edl2 = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                         run_index=7, calibration=_calib(), assets=[lrf, main], prefer_proxy=True)
        self.assertTrue(all(c["asset_id"] == "ast_lrf" for c in edl2["clips"]))
        self.assertTrue(any("LRF" in w for w in edl2["warnings"]))
        # 只有 LRF 没有主素材时仍保留 LRF
        edl3 = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                         run_index=7, calibration=_calib(), assets=[lrf])
        self.assertTrue(all(c["asset_id"] == "ast_lrf" for c in edl3["clips"]))

    def test_cache_key_changes_with_edl_and_options_not_generated_at(self):
        edl = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                        run_index=7, calibration=_calib(), assets=[ASSET])
        k1 = render_cache_key(edl, {"crf": 20})
        self.assertEqual(k1, render_cache_key(dict(edl, generated_at="2099-01-01T00:00:00Z"), {"crf": 20}))
        self.assertNotEqual(k1, render_cache_key(edl, {"crf": 18}))
        edl2 = dict(edl)
        edl2["clips"] = [dict(edl["clips"][0], source_out_s=145.0)] + [dict(c) for c in edl["clips"][1:]]
        self.assertNotEqual(k1, render_cache_key(edl2, {"crf": 20}))


class CardAssTests(_Base):
    def test_opening_and_ending_card_content(self):
        edl = build_edl(self.conn, date="2026-12-15", preset_name="tiktok_30s", cfg=self.cfg,
                        run_index=7, calibration=_calib(), assets=[ASSET])
        op = hud.build_card_ass("opening", edl, duration_s=1.5)
        for needle in ("雪日高光", "2026-12-15 · 第7趟", "3 段精选", "IQ 117", "PlayResX: 1080"):
            self.assertIn(needle, op)
        end = hud.build_card_ass("ending", edl, duration_s=2.0)
        for needle in ("雪日数据卡", "2026-12-15", "整趟峰值", "51.1°", "36.1 km/h",
                       "精选段落", "第4段 · 第3段 · 第2段", "非剪辑片段实测"):
            self.assertIn(needle, end)

    def test_hud_safe_margins_are_configurable(self):
        clip = {
            "run_index": 7, "segment_index": 2, "stats_scope": "source_segment",
            "playback_rate": 1.0, "source_in_s": 0, "source_out_s": 2,
            "hud": {"iq": 117, "max_edge_angle_deg": 41.4, "max_speed_kmh": 36.1},
        }
        a = hud.build_hud_ass(clip, date="2026-12-15", duration_s=2.0, safe_margin_top=320, safe_margin_x=120)
        self.assertIn("\\pos(120,320)", a)


def _small_edl(src_name: str, *, rate: float = 1.0):
    clip = {
        "clip_id": "c0", "asset_id": "ast_x", "asset_file": src_name,
        "run_id": "r7", "run_index": 7, "segment_index": 2,
        "source_in_s": 1.0, "source_out_s": 3.0, "timeline_in_s": 0.0,
        "playback_rate": rate, "view": {"yaw": 0, "pitch": 0, "fov": 90},
        "stats_scope": "source_segment", "boundary_source": "inferred", "review_status": "pending",
        "hud": {"iq": 117, "max_edge_angle_deg": 41.4, "max_speed_kmh": 36.1, "turn_count": 11,
                "iq_dimensions": {"timing": 118.1, "pressure": 101.9, "flow": 116.2, "consistency": 98.8},
                "run_max_edge_angle_deg": 51.1, "run_max_speed_kmh": 36.1},
    }
    return {
        "schema_version": 1, "preset": "test_small", "date": "2026-12-15",
        "canvas": {"width": 270, "height": 480, "fps": 15}, "clips": [clip],
        "run": {"run_id": "r7", "run_index": 7, "iq": 117},
        "warnings": [],
    }


@unittest.skipUnless(HAS_FFMPEG, "需要 ffmpeg 与 ffprobe")
class RenderM3E2ETests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.src = self.dir / "CAM_20261215121830_0001_D.test.mp4"
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=270x480:rate=15:duration=8",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "64k", "-shortest", str(self.src),
        ]
        subprocess.run(cmd, capture_output=True, check=True, timeout=120)

    def tearDown(self):
        self.tmp.cleanup()

    def test_render_with_bookends(self):
        out = self.dir / "cards.mp4"
        res = render_edl(_small_edl(self.src.name), out, source_root=self.dir, preset="ultrafast",
                         crf=30, bookends=True, opening_s=1.0, ending_s=1.5)
        self.assertTrue(res.verified, res.verify_errors)
        # 1 opening + 1 content + 1 ending + 1 concat
        self.assertEqual(len(res.commands), 4)
        self.assertAlmostEqual(res.expected_duration_s, 4.5, places=2)
        self.assertAlmostEqual(res.duration_s, 4.5, delta=0.4)
        self.assertEqual((res.width, res.height), (270, 480))

    def test_render_slowmo_clip(self):
        out = self.dir / "slow.mp4"
        res = render_edl(_small_edl(self.src.name, rate=0.5), out, source_root=self.dir,
                         preset="ultrafast", crf=30, hud_enabled=False)
        self.assertTrue(res.verified, res.verify_errors)
        self.assertAlmostEqual(res.expected_duration_s, 4.0, places=2)
        self.assertAlmostEqual(res.duration_s, 4.0, delta=0.4)
        cut = res.commands[0]
        vf = cut[cut.index("-vf") + 1]
        self.assertIn("setpts=PTS/0.5", vf)
        self.assertIn("atempo=0.5", cut)


class DayModeAndPanoramaTests(_Base):
    def _assets_1217(self):
        from datetime import datetime
        return [
            AssetWindow("ast_73", None, parse_aware("2026-12-17T11:27:27+08:00"), 16171, "mp4"),
            AssetWindow("ast_74", None, parse_aware("2026-12-17T11:29:05+08:00"), 170773, "osv"),
            AssetWindow("ast_75", None, parse_aware("2026-12-17T11:39:42+08:00"), 138859, "osv"),
            AssetWindow("ast_76", None, parse_aware("2026-12-17T12:32:42+08:00"), 125867, "osv"),
        ]

    def test_all_runs_day_highlight_edl(self):
        assets = self._assets_1217()
        cal = Calibration(offset_ms=0.0, drift=0.0, residual_ms=0.0, confidence="uncalibrated",
                          ref_camera_utc=iso_utc(assets[0].camera_start), anchors=[])
        edl = build_edl(self.conn, date="2026-12-17", preset_name="tiktok_30s", cfg=self.cfg,
                        calibration=cal, assets=assets, all_runs=True)
        self.assertEqual(validate_edl(edl), [])
        self.assertTrue(edl["day_mode"])
        self.assertAlmostEqual(edl["selection"]["achieved_duration_s"], 30.0, places=2)
        self.assertEqual([c["run_index"] for c in edl["clips"]], [9, 3, 2])
        self.assertEqual([c["segment_index"] for c in edl["clips"]], [1, 1, 1])
        self.assertEqual([c["asset_id"] for c in edl["clips"]], ["ast_76", "ast_75", "ast_74"])
        self.assertEqual(edl["clips"][0]["hud"]["iq"], 115)
        end = hud.build_card_ass("ending", edl, duration_s=2.0)
        for needle in ("雪日数据卡", "最佳分段  IQ 115", "来自 3 趟", "第9趟第2段 · 第3趟第2段 · 第2趟第2段"):
            self.assertIn(needle, end)
        op = hud.build_card_ass("opening", edl, duration_s=1.2)
        self.assertIn("2026-12-17 · 雪日精选", op)
        self.assertIn("最佳 IQ 115", op)      # 雪日集锦用入选片段最佳 IQ
        self.assertNotIn("IQ 91", op)         # 不显示 edl.run 的单趟 IQ（第1趟 IQ91 易误导）

    def test_panorama_build_spec(self):
        from snowboard import panorama

        spec = panorama.build_spec("C:/x/CAM.OSV", 22.0, 32.0, "C:/out/c.mp4",
                                   size=(1080, 1920), fps=30, yaw=10, pitch=-5, fov=80)
        self.assertEqual(spec["src"], "C:/x/CAM.OSV")
        self.assertEqual((spec["in"], spec["out"]), (22.0, 32.0))
        self.assertEqual(spec["size"], [1080, 1920])
        self.assertEqual(spec["fps"], 30)
        self.assertEqual(spec["proj"], "flat")
        self.assertEqual(spec["seam"], "flow")
        self.assertEqual(spec["stabilize"], "level")
        self.assertEqual(spec["keys"], [{"t": 0, "yaw": 10.0, "pitch": -5.0, "fov": 80.0}])
        from snowboard.errors import RenderError
        with self.assertRaises(RenderError):
            panorama.build_spec("C:/x/CAM.OSV", 5.0, 5.0, "C:/out/c.mp4")


if __name__ == "__main__":
    unittest.main()
