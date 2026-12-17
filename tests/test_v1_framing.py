"""自动取景（OSV 骑手跟踪）单测：view 校验、静态回退、自动取景接入、spec 关键帧。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from snowboard import cli  # noqa: E402
from snowboard import db as db_mod  # noqa: E402
from snowboard import ingest as ingest_mod  # noqa: E402
from snowboard import panorama  # noqa: E402
from snowboard.config import load_config  # noqa: E402
from snowboard.edl import (  # noqa: E402
    _resolve_clip_view, build_edl, load_edl, save_edl, validate_edl,
)
from snowboard.errors import RenderError  # noqa: E402
from snowboard.paths import DEFAULT_CONFIG, DEFAULT_RAW_ROOT  # noqa: E402
from snowboard.sync import AssetWindow, Calibration  # noqa: E402
from snowboard.timeutil import iso_utc, parse_aware  # noqa: E402

CAM = parse_aware("2026-12-17T12:32:42+08:00")
CANVAS = {"width": 1080, "height": 1920, "fps": 30}


def _calib() -> Calibration:
    return Calibration(offset_ms=0.0, drift=0.0, residual_ms=0.0, confidence="high",
                       ref_camera_utc=iso_utc(CAM), anchors=[])


def _keys(n: int = 4, dur: float = 10.0):
    step = dur / (n - 1)
    return [{"t": round(i * step, 3), "yaw": round(-120.0 + i * 5, 2),
             "pitch": round(-8.0 + i, 2), "fov": 100.0} for i in range(n)]


class SpecKeysTests(unittest.TestCase):
    def test_build_spec_with_keys_sorted_and_fov_default(self):
        ks = [{"t": 5.0, "yaw": 10, "pitch": -5, "fov": 96},
              {"t": 0.0, "yaw": 0, "pitch": -8}]
        spec = panorama.build_spec("C:/x/CAM.OSV", 22.0, 32.0, "C:/out/c.mp4",
                                   size=(1080, 1920), fps=30, fov=100, keys=ks)
        self.assertEqual([k["t"] for k in spec["keys"]], [0.0, 5.0])
        self.assertEqual(spec["keys"][0]["fov"], 100.0)   # 缺省用 fov
        self.assertEqual(spec["keys"][1]["fov"], 96.0)
        self.assertEqual((spec["in"], spec["out"]), (22.0, 32.0))

    def test_build_spec_rejects_bad_keys(self):
        with self.assertRaises(RenderError):
            panorama.build_spec("C:/x/CAM.OSV", 0.0, 5.0, "C:/out/c.mp4", keys=[{"t": 0, "yaw": "x"}])
        with self.assertRaises(RenderError):
            panorama.build_spec("C:/x/CAM.OSV", 0.0, 5.0, "C:/out/c.mp4", keys=["bad"])

    def test_static_spec_unchanged(self):
        spec = panorama.build_spec("C:/x/CAM.OSV", 0.0, 5.0, "C:/out/c.mp4", yaw=12, pitch=-3, fov=90)
        self.assertEqual(spec["keys"], [{"t": 0, "yaw": 12.0, "pitch": -3.0, "fov": 90.0}])


class ViewValidationTests(unittest.TestCase):
    def _edl(self, view):
        return {
            "schema_version": 1, "preset": "tiktok_30s", "date": "2026-12-17",
            "canvas": dict(CANVAS),
            "clips": [{
                "clip_id": "c1", "asset_id": "a", "run_id": "r", "segment_index": 0,
                "source_in_s": 22.0, "source_out_s": 32.0, "timeline_in_s": 0.0,
                "playback_rate": 1.0, "stats_scope": "source_segment",
                "hud": {}, "boundary_source": "inferred", "view": view,
            }],
        }

    def test_static_view_ok_and_bad(self):
        self.assertEqual(validate_edl(self._edl({"yaw": 0, "pitch": 0, "fov": 90})), [])
        errs = validate_edl(self._edl({"yaw": 0, "pitch": 0}))
        self.assertTrue(any("view.fov" in e for e in errs))
        errs = validate_edl(self._edl("wide"))
        self.assertTrue(any("view 必须为对象" in e for e in errs))

    def test_keys_view_ok(self):
        view = {"auto": True, "fov": 100.0, "rider_coverage": 1.0, "keys": _keys()}
        self.assertEqual(validate_edl(self._edl(view)), [])

    def test_keys_view_errors(self):
        bad_order = _keys()
        bad_order[1]["t"], bad_order[2]["t"] = bad_order[2]["t"], bad_order[1]["t"]
        errs = validate_edl(self._edl({"keys": bad_order}))
        self.assertTrue(any("升序" in e for e in errs))

        out_of_range = _keys()
        out_of_range[-1]["t"] = 99.0
        errs = validate_edl(self._edl({"keys": out_of_range}))
        self.assertTrue(any("超出片段范围" in e for e in errs))

        errs = validate_edl(self._edl({"keys": []}))
        self.assertTrue(any("非空数组" in e for e in errs))

        missing = _keys()
        del missing[0]["pitch"]
        errs = validate_edl(self._edl({"keys": missing}))
        self.assertTrue(any("pitch 必须为数字" in e for e in errs))

        narrow = _keys()
        narrow[0]["fov"] = 5.0
        errs = validate_edl(self._edl({"keys": narrow}))
        self.assertTrue(any("20–170" in e for e in errs))


class ResolveViewTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.tmp = tempfile.TemporaryDirectory()
        self.osv = Path(self.tmp.name) / "CAM_20261217123241_0076_D.OSV"
        self.osv.write_bytes(b"fake")

    def tearDown(self):
        self.tmp.cleanup()

    def _resolve(self, asset_path, **kw):
        return _resolve_clip_view(self.cfg, asset_path=asset_path, src_in=22.0, src_out=32.0,
                                  canvas=CANVAS, auto_frame=kw.get("auto_frame"),
                                  view_override=kw.get("view_override"))

    def test_non_osv_uses_static_default(self):
        view, warn = self._resolve(r"C:\x\CAM_20261217123241_0076_D.MP4")
        self.assertEqual(view, {"yaw": 0.0, "pitch": 0.0, "fov": 90.0})
        self.assertIsNone(warn)

    def test_missing_osv_skips_auto(self):
        view, warn = self._resolve(str(Path(self.tmp.name) / "missing.OSV"))
        self.assertEqual(view["fov"], 90.0)
        self.assertNotIn("keys", view)
        self.assertIsNone(warn)

    def test_no_auto_frame_flag(self):
        view, warn = self._resolve(str(self.osv), auto_frame=False)
        self.assertEqual(view, {"yaw": 0.0, "pitch": 0.0, "fov": 90.0})
        self.assertIsNone(warn)

    def test_view_override_wins(self):
        view, warn = self._resolve(str(self.osv), view_override={"yaw": 180, "pitch": -10, "fov": 95})
        self.assertEqual(view, {"yaw": 180, "pitch": -10, "fov": 95})
        self.assertIsNone(warn)

    def test_auto_view_success(self):
        fake = {"keys": _keys(), "fov": 100.0, "coverage": 1.0, "detected": 20, "samples": 20}
        with mock.patch.object(panorama, "auto_view", return_value=fake) as m:
            view, warn = self._resolve(str(self.osv))
        self.assertTrue(view["auto"])
        self.assertEqual(len(view["keys"]), 4)
        self.assertEqual(view["rider_coverage"], 1.0)
        self.assertEqual(view["target_x"], 0.72)
        self.assertIsNone(warn)
        m.assert_called_once()
        args, kwargs = m.call_args
        self.assertEqual(args[1:3], (22.0, 32.0))
        self.assertEqual(kwargs["size"], (1080, 1920))

    def test_auto_view_low_coverage_warns(self):
        fake = {"keys": _keys(), "fov": 100.0, "coverage": 0.4}
        with mock.patch.object(panorama, "auto_view", return_value=fake):
            view, warn = self._resolve(str(self.osv))
        self.assertTrue(view["auto"])
        self.assertIn("检出率偏低", warn)

    def test_auto_view_failure_falls_back(self):
        with mock.patch.object(panorama, "auto_view", side_effect=RenderError("boom")):
            view, warn = self._resolve(str(self.osv))
        self.assertEqual(view, {"yaw": 0.0, "pitch": 0.0, "fov": 90.0})
        self.assertIn("自动取景失败", warn)
        self.assertIn("boom", warn)

    def test_auto_view_no_rider_falls_back(self):
        with mock.patch.object(panorama, "auto_view", return_value={"keys": [], "coverage": 0.0}):
            view, warn = self._resolve(str(self.osv))
        self.assertEqual(view["fov"], 90.0)
        self.assertIn("未检测到骑手", warn)


class BuildEdlAutoFrameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.conn = db_mod.connect(Path(cls.tmp.name) / "catalog.sqlite")
        db_mod.init_db(cls.conn, now_iso="2026-12-17T00:00:00Z")
        ingest_mod.ingest_all(cls.conn, DEFAULT_RAW_ROOT)
        cls.cfg = load_config()
        cls.osv = Path(cls.tmp.name) / "CAM_20261217123241_0076_D.OSV"
        cls.osv.write_bytes(b"fake")

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls.tmp.cleanup()

    def _asset(self):
        return AssetWindow("ast_76", str(self.osv), CAM, 125867, "osv")

    def test_build_edl_embeds_auto_view_keys(self):
        fake = {"keys": _keys(21, 10.0), "fov": 100.0, "coverage": 1.0}
        with mock.patch.object(panorama, "auto_view", return_value=fake):
            edl = build_edl(self.conn, date="2026-12-17", preset_name="tiktok_30s", cfg=self.cfg,
                            run_index=9, calibration=_calib(), assets=[self._asset()])
        self.assertEqual(validate_edl(edl), [])
        clip = edl["clips"][0]
        self.assertEqual(clip["source_in_s"], 22.0)
        self.assertEqual(clip["source_out_s"], 32.0)
        self.assertTrue(clip["view"]["auto"])
        self.assertEqual(len(clip["view"]["keys"]), 21)
        self.assertEqual(clip["view"]["fov"], 100.0)
        self.assertEqual(clip["view"]["keys"][-1]["t"], 10.0)
        # 取景不同 → 输入指纹不同（触发重新渲染）
        from snowboard.edl import input_hash
        edl2 = build_edl(self.conn, date="2026-12-17", preset_name="tiktok_30s", cfg=self.cfg,
                         run_index=9, calibration=_calib(), assets=[self._asset()], auto_frame=False)
        self.assertNotEqual(input_hash(edl), input_hash(edl2))
        self.assertEqual(edl2["clips"][0]["view"], {"yaw": 0.0, "pitch": 0.0, "fov": 90.0})

    def test_static_override_via_build_edl(self):
        edl = build_edl(self.conn, date="2026-12-17", preset_name="tiktok_30s", cfg=self.cfg,
                        run_index=9, calibration=_calib(), assets=[self._asset()],
                        view_override={"yaw": 180.0, "pitch": -12.0, "fov": 96.0})
        self.assertEqual(edl["clips"][0]["view"], {"yaw": 180.0, "pitch": -12.0, "fov": 96.0})


class CliViewHelpersTests(unittest.TestCase):
    def test_parse_view_arg(self):
        self.assertEqual(cli._parse_view_arg("180,-12,96"), {"yaw": 180.0, "pitch": -12.0, "fov": 96.0})
        with self.assertRaises(Exception):
            cli._parse_view_arg("180,-12")
        with self.assertRaises(Exception):
            cli._parse_view_arg("a,b,c")
        with self.assertRaises(Exception):
            cli._parse_view_arg("0,0,500")

    def test_view_summary(self):
        self.assertEqual(cli._view_summary(None), "默认")
        self.assertIn("静态", cli._view_summary({"yaw": 0, "pitch": 0, "fov": 90}))
        s = cli._view_summary({"fov": 100, "rider_coverage": 1.0, "keys": _keys()})
        self.assertIn("自动跟踪 keys=4", s)
        self.assertIn("骑手检出=1.0", s)


class AdjustRetrackTests(unittest.TestCase):
    """adjust 改源区间后自动重算骑手跟踪关键帧；失败保留原 keys。"""

    def setUp(self):
        import argparse
        import json as _json

        self.argparse = argparse
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.db = root / "catalog.sqlite"
        self.conn = db_mod.connect(self.db)
        db_mod.init_db(self.conn, now_iso="2026-12-17T00:00:00Z")
        self.osv = root / "CAM_20261217123241_0076_D.OSV"
        self.osv.write_bytes(b"fake")
        with self.conn:
            self.conn.execute(
                "INSERT INTO asset(asset_id, path, kind, start_source, indexed_at) VALUES (?,?,?,?,?)",
                ("ast_x", str(self.osv), "osv", "filename", "2026-12-17T00:00:00Z"))
        self.pdir = root / "projects"
        self.edl = {
            "schema_version": 1, "preset": "tiktok_30s", "date": "2026-12-17",
            "canvas": dict(CANVAS), "run": {}, "selection": {"achieved_duration_s": 10.0},
            "warnings": [], "day_mode": False,
            "clips": [{
                "clip_id": "c1", "asset_id": "ast_x", "run_id": "r", "segment_index": 0,
                "source_in_s": 22.0, "source_out_s": 32.0, "timeline_in_s": 0.0,
                "playback_rate": 1.0, "stats_scope": "source_segment",
                "hud": {}, "boundary_source": "inferred", "review_status": "pending",
                "view": {"auto": True, "fov": 100.0, "rider_coverage": 1.0, "keys": _keys()},
            }],
        }
        save_edl(self.edl, self.pdir / "p1")
        self._json = _json

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _args(self, **kw):
        base = dict(project="p1", clip="c1", source_in=None, source_out=None,
                    playback_rate=None, move_to=None, projects_dir=str(self.pdir),
                    db=str(self.db), config=str(DEFAULT_CONFIG))
        base.update(kw)
        return self.argparse.Namespace(**base)

    def test_adjust_retracks_auto_view(self):
        fake = {"keys": _keys(5, 11.0), "fov": 100.0, "coverage": 1.0}
        with mock.patch.object(panorama, "auto_view", return_value=fake) as m:
            rc = cli.cmd_adjust(self._args(source_out=33.0))
        self.assertEqual(rc, 0)
        edl = load_edl(self.pdir / "p1" / "edl.json")
        clip = edl["clips"][0]
        self.assertEqual(clip["source_out_s"], 33.0)
        self.assertEqual(len(clip["view"]["keys"]), 5)
        self.assertEqual(clip["view"]["keys"][-1]["t"], 11.0)
        args, _kwargs = m.call_args
        self.assertEqual(args[1:3], (22.0, 33.0))

    def test_adjust_without_range_change_keeps_keys(self):
        with mock.patch.object(panorama, "auto_view") as m:
            rc = cli.cmd_adjust(self._args(playback_rate=0.8))
        self.assertEqual(rc, 0)
        m.assert_not_called()
        edl = load_edl(self.pdir / "p1" / "edl.json")
        self.assertEqual(len(edl["clips"][0]["view"]["keys"]), 4)

    def test_adjust_retrack_failure_keeps_old_keys(self):
        with mock.patch.object(panorama, "auto_view", side_effect=RenderError("tracker down")):
            rc = cli.cmd_adjust(self._args(source_out=31.0))
        self.assertEqual(rc, 0)
        edl = load_edl(self.pdir / "p1" / "edl.json")
        clip = edl["clips"][0]
        self.assertEqual(clip["source_out_s"], 31.0)
        # 保留旧 keys（不覆盖成静态），只裁掉超出新区间 9.0s 的末尾关键帧
        self.assertEqual(len(clip["view"]["keys"]), 3)
        self.assertLessEqual(clip["view"]["keys"][-1]["t"], 9.0)
        self.assertTrue(clip["view"].get("auto"))


if __name__ == "__main__":
    unittest.main()
