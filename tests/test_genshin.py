import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import games  # noqa: F401 - 确保内置游戏已注册
from core.adapter import get_adapter
from core.models import AccountData, GachaRecord
from core.storage import load_account_data
from games.genshin.analyzer import (
    build_character_pool_state,
    build_chronicled_pool_state,
    build_weapon_pool_state,
    print_account_report,
)
from games.genshin.calibration import (
    AccountCalibration,
    CHRONICLED_OUTCOME_GUARANTEED,
    CHRONICLED_OUTCOME_LOSS,
    CHRONICLED_OUTCOME_WIN,
    CharacterCalibration,
    ChronicledCalibration,
    WEAPON_OUTCOME_LOSS_STD,
    WEAPON_OUTCOME_LOSS_UP,
    WEAPON_OUTCOME_WIN,
    WeaponCalibration,
)
from games.genshin.importer import export_uigf_file, import_uigf_file
from games.genshin.url_finder import normalize_gacha_url


def _gs_rec(
    rec_id: str,
    pool_type: str,
    time_str: str,
    name: str,
    rank_type: str = "5",
    item_type: str = "角色",
    raw_pool_type: str = "",
) -> GachaRecord:
    return GachaRecord(
        record_id=rec_id,
        pool_type=pool_type,
        raw_pool_type=raw_pool_type or pool_type,
        time=time_str,
        name=name,
        item_type=item_type,
        rank_type=rank_type,
    )


class TestGenshin(unittest.TestCase):
    def test_registry_and_url_normalize(self) -> None:
        gs = get_adapter("genshin")
        az = get_adapter("azur")
        self.assertEqual(gs.display_name, "原神")
        self.assertEqual(az.display_name, "蓝原")
        self.assertTrue(gs.capabilities.stats_analysis)
        self.assertFalse(az.capabilities.stats_analysis)
        self.assertTrue(az.capabilities.simulator)

        valid = normalize_gacha_url(
            '  "https://public-operation-hk4e.mihoyo.com/gacha_info/api/getGachaLog?authkey=abc123&gacha_type=301#/log"  '
        )
        self.assertEqual(
            valid,
            "https://public-operation-hk4e.mihoyo.com/gacha_info/api/getGachaLog?authkey=abc123&gacha_type=301",
        )
        self.assertIsNone(normalize_gacha_url("https://example.com/other?authkey=abc"))
        self.assertIsNone(normalize_gacha_url("https://example.com/gacha_info/api/getGachaLog?gacha_type=301"))

    def test_uigf_import_and_export_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1. UIGF v4.0 导入
            v4_path = tmp_dir / "v4.json"
            v4_payload = {
                "info": {"version": "v4.0"},
                "hk4e": [
                    {
                        "uid": "10001",
                        "timezone": 8,
                        "lang": "zh-cn",
                        "list": [
                            {
                                "uigf_gacha_type": "301",
                                "gacha_type": "400",
                                "item_id": "",
                                "count": "1",
                                "time": "2026-01-01 12:00:00",
                                "name": "芙宁娜",
                                "item_type": "角色",
                                "rank_type": "5",
                                "id": "1001",
                            }
                        ],
                    }
                ],
            }
            v4_path.write_text(json.dumps(v4_payload, ensure_ascii=False), encoding="utf-8")
            res_v4 = import_uigf_file(str(v4_path), data_dir=tmp_dir)
            self.assertEqual(len(res_v4), 1)
            self.assertEqual((res_v4[0][0], res_v4[0][2], res_v4[0][3]), ("10001", 1, 1))

            # 2. UIGF v2/v3 合并导入同一账号
            v3_path = tmp_dir / "v3.json"
            v3_payload = {
                "info": {"uid": "10001", "lang": "zh-cn", "region_time_zone": 8},
                "list": [
                    {
                        "gacha_type": "400",
                        "time": "2026-01-01 12:00:00",
                        "name": "芙宁娜",
                        "item_type": "角色",
                        "rank_type": "5",
                        "id": "1001",
                    },
                    {
                        "gacha_type": "200",
                        "time": "2026-01-02 12:00:00",
                        "name": "琴",
                        "item_type": "角色",
                        "rank_type": "5",
                        "id": "1002",
                    },
                ],
            }
            v3_path.write_text(json.dumps(v3_payload, ensure_ascii=False), encoding="utf-8")
            res_v3 = import_uigf_file(str(v3_path), data_dir=tmp_dir)
            self.assertEqual((res_v3[0][0], res_v3[0][2], res_v3[0][3]), ("10001", 2, 1))

            account = load_account_data("genshin", "10001", data_dir=tmp_dir)
            self.assertIsNotNone(account)

            # 3. 导出为 UIGF v4.0 后再导入空目录验证往返一致
            out_path = tmp_dir / "exported.json"
            export_uigf_file(account, out_path)
            exported_raw = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(exported_raw["info"]["version"], "v4.0")
            self.assertEqual(len(exported_raw["hk4e"][0]["list"]), 2)

            round_dir = tmp_dir / "round"
            res_round = import_uigf_file(str(out_path), data_dir=round_dir)
            self.assertEqual((res_round[0][0], res_round[0][2], res_round[0][3]), ("10001", 2, 2))

    def test_analyzer_radiance_up_windows_and_weapon_calibration(self) -> None:
        # 测试：1) 提纳里在历史 UP 窗口内不算歪；2) 琴歪后触发大保底；3) 捕获明光计数与标记
        char_records = [
            _gs_rec("1", "301", "2022-08-25 12:00:00", "提纳里", "5", "角色"),
            _gs_rec("2", "301", "2024-01-01 12:00:00", "琴", "5", "角色"),
            _gs_rec("3", "301", "2024-02-01 12:00:00", "闲云", "5", "角色"),
            _gs_rec("4", "301", "2024-09-01 12:00:00", "玛拉妮", "5", "角色"),
        ]
        cal = CharacterCalibration(
            configured=True,
            initial_pity=0,
            initial_guaranteed=False,
            initial_radiance_counter=1,
            radiance_ids=["4"],
        )
        state = build_character_pool_state(char_records, cal)
        self.assertEqual(len(state.history), 4)
        self.assertTrue(state.history[0].is_up)     # 提纳里 UP 窗口内不歪
        self.assertFalse(state.history[1].is_up)    # 琴歪常驻 -> guaranteed=True, counter=1
        self.assertTrue(state.history[2].is_up)     # 大保底
        self.assertFalse(state.history[2].was_small_pity)
        self.assertTrue(state.history[3].radiance)  # 标记为捕获明光
        self.assertEqual(state.radiance_counter, 1)

        # 武器定轨解析（含跨期命定值清零与歪常驻场景）
        weapon_records = [
            _gs_rec("10", "302", "2025-01-01 10:00:00", "静水流涌之辉", "5", "武器"),
            _gs_rec("11", "302", "2025-02-01 10:00:00", "有乐御簾切", "5", "武器"),
            _gs_rec("12", "302", "2025-03-01 10:00:00", "赦罪", "5", "武器"),
            _gs_rec("13", "302", "2025-04-01 10:00:00", "狼的末路", "5", "武器"),
            _gs_rec("14", "302", "2025-06-01 10:00:00", "天空之傲", "5", "武器"),
            _gs_rec("15", "302", "2025-08-01 10:00:00", "雾切之回光", "5", "武器"),
        ]
        w_cal = WeaponCalibration(
            configured=True,
            gold_outcomes={
                "10": WEAPON_OUTCOME_WIN,
                "11": WEAPON_OUTCOME_LOSS_UP,
                # 12 缺省时由 1/1 命定值自动判定为满定轨必出
                "13": WEAPON_OUTCOME_LOSS_STD,
                # 14 跨期清零后歪常驻（不再被强行判成满定轨）
                "14": WEAPON_OUTCOME_LOSS_STD,
                # 15 跨期清零后直出定轨
                "15": WEAPON_OUTCOME_WIN,
            },
        )
        w_state, all_resolved = build_weapon_pool_state(weapon_records, w_cal)
        self.assertTrue(all_resolved)
        self.assertTrue(w_state.history[0].is_up)
        self.assertFalse(w_state.history[1].is_up)
        self.assertTrue(w_state.history[2].is_up)     # 满定轨自动判定
        self.assertFalse(w_state.history[2].was_small_pity)
        self.assertFalse(w_state.history[3].is_up)    # 歪常驻 -> 1/1
        self.assertFalse(w_state.history[4].is_up)    # 跨期清零后显式歪常驻
        self.assertTrue(w_state.history[4].was_small_pity)
        self.assertTrue(w_state.history[5].is_up)     # 跨期清零后显式直出定轨
        self.assertTrue(w_state.history[5].was_small_pity)
        self.assertFalse(w_state.guaranteed)

        # 集录定轨解析（含跨期命定值清零场景）
        chronicled_records = [
            _gs_rec("30", "500", "2024-03-15 10:00:00", "优菈", "5", "角色"),
            _gs_rec("31", "500", "2024-03-20 10:00:00", "迪卢克", "5", "角色"),
            _gs_rec("32", "500", "2024-03-21 10:00:00", "阿贝多", "5", "角色"),
            _gs_rec("33", "500", "2025-01-22 10:00:00", "七七", "5", "角色"),
            _gs_rec("34", "500", "2025-06-01 10:00:00", "神里绫华", "5", "角色"),
        ]
        ch_cal = ChronicledCalibration(
            configured=True,
            gold_outcomes={
                "30": CHRONICLED_OUTCOME_WIN,
                "31": CHRONICLED_OUTCOME_LOSS,
                "32": CHRONICLED_OUTCOME_GUARANTEED,
                "33": CHRONICLED_OUTCOME_LOSS,
                # 34 跨期命定值清零后直接直出定轨
                "34": CHRONICLED_OUTCOME_WIN,
            },
        )
        ch_state, ch_resolved = build_chronicled_pool_state(chronicled_records, ch_cal)
        self.assertTrue(ch_resolved)
        self.assertTrue(ch_state.history[0].is_up)
        self.assertTrue(ch_state.history[0].was_small_pity)
        self.assertFalse(ch_state.history[1].is_up)
        self.assertTrue(ch_state.history[2].is_up)
        self.assertFalse(ch_state.history[2].was_small_pity)  # 满定轨自动判定
        self.assertFalse(ch_state.history[3].is_up)
        self.assertTrue(ch_state.history[4].is_up)
        self.assertTrue(ch_state.history[4].was_small_pity)   # 跨期清零后按显式直出判定
        self.assertFalse(ch_state.guaranteed)

        # 报告输出冒烟
        acc = AccountData(
            game_id="genshin",
            uid="999",
            records=char_records
            + weapon_records
            + chronicled_records
            + [_gs_rec("20", "200", "2025-01-01 10:00:00", "阿莫斯之弓", "5", "武器")],
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            print_account_report(
                acc,
                calibration=AccountCalibration(uid="999", character=cal, weapon=w_cal, chronicled=ch_cal),
            )
        out = buf.getvalue()
        self.assertIn("原神账号抽卡总览", out)
        self.assertIn("捕获明光", out)
        self.assertIn("已校准定轨", out)
        self.assertIn("已校准集录定轨", out)
        self.assertIn("角色池、武器池、集录池", out)

    def test_real_sample_uigf_if_present(self) -> None:
        sample = Path(__file__).resolve().parent.parent / "data" / "uigf_123084955.json"
        if not sample.is_file():
            self.skipTest("本地样本 data/uigf_123084955.json 不存在")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            results = import_uigf_file(str(sample), data_dir=tmp_dir)
            self.assertGreaterEqual(len(results), 1)
            uid = results[0][0]
            account = load_account_data("genshin", uid, data_dir=tmp_dir)
            self.assertIsNotNone(account)
            adapter = get_adapter("genshin")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                adapter.render_report(account, data_dir=tmp_dir)
            out = buf.getvalue()
            self.assertIn(f"UID: {uid}", out)
            self.assertIn("角色活动祈愿", out)


if __name__ == "__main__":
    unittest.main()
