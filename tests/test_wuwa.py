import contextlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import games  # noqa: F401 - 确保内置游戏已注册
from core.adapter import get_adapter, get_pool_config
from core.errors import FetchError
from core.models import AccountData, GachaRecord, Pool
from core.simulator import GachaSimulator
from core.stats_engine import GachaStatsEngine
from core.storage import load_account_data, merge_and_save_account
from games.wuwa.analyzer import (
    build_character_pool_state,
    build_simple_pool_state,
    print_account_report,
)
from games.wuwa.calibration import (
    AccountCalibration,
    CharacterCalibration,
    SimplePityCalibration,
    load_calibration,
    reset_calibration,
    save_calibration,
)
from games.wuwa.config import (
    STANDARD_CHAR_TOTAL,
    STANDARD_WEAPON_TOTAL,
    WUWA_NOVICE_POOL_CONFIG,
)
from games.wuwa.fetcher import (
    CN_API_ENDPOINT,
    GLOBAL_API_ENDPOINT,
    fetch_all_pools,
    get_api_endpoint,
    probe_uid,
)
from games.wuwa.importer import export_wwgf_file, import_wuwa_file
from games.wuwa.url_finder import (
    decode_wuwa_log_bytes,
    extract_urls_from_log_file,
    find_wuwa_urls_local,
    normalize_wuwa_url,
    parse_wuwa_url_params,
)


def _ww_rec(
    pool_type: str,
    time_str: str,
    name: str,
    rank_type: str = "5",
    item_type: str = "角色",
    record_id: str = "",
) -> GachaRecord:
    return GachaRecord(
        record_id=record_id,
        pool_type=pool_type,
        raw_pool_type=pool_type,
        time=time_str,
        name=name,
        item_type=item_type,
        rank_type=rank_type,
    )


class TestWuwa(unittest.TestCase):
    def test_registry_and_capabilities(self) -> None:
        ww = get_adapter("wuwa")
        self.assertEqual(ww.display_name, "鸣潮")
        self.assertTrue(ww.capabilities.auto_fetch)
        self.assertIn("win32", ww.capabilities.auto_fetch_platforms)
        self.assertIn("darwin", ww.capabilities.auto_fetch_platforms)
        self.assertTrue(ww.capabilities.manual_fetch)
        self.assertTrue(ww.capabilities.stats_analysis)
        self.assertTrue(ww.capabilities.calibration)
        self.assertTrue(ww.capabilities.import_external)
        self.assertTrue(ww.capabilities.export_external)
        self.assertTrue(ww.capabilities.simulator)
        self.assertEqual(STANDARD_CHAR_TOTAL, 5)
        self.assertEqual(STANDARD_WEAPON_TOTAL, 10)

    def test_probability_curve_and_expected_values(self) -> None:
        engine = GachaStatsEngine()
        char_cfg = get_pool_config("wuwa", Pool.CHARACTER)
        weapon_cfg = get_pool_config("wuwa", Pool.WEAPON)
        std_char_cfg = get_pool_config("wuwa", Pool.STANDARD_CHARACTER)
        std_weapon_cfg = get_pool_config("wuwa", Pool.STANDARD_WEAPON)

        # 基于大样本实测的分段软保底曲线：单金期望 54.10 抽，50/50 角色 UP 期望 81.15 抽
        e_gold = engine.get_expected_pulls(char_cfg)
        self.assertAlmostEqual(e_gold, 54.10, delta=0.05)
        self.assertAlmostEqual(engine.get_expected_pulls(weapon_cfg), e_gold, places=6)
        self.assertAlmostEqual(engine.get_expected_pulls(std_char_cfg), e_gold, places=6)
        self.assertAlmostEqual(engine.get_expected_pulls(std_weapon_cfg), e_gold, places=6)

        self.assertAlmostEqual(engine.get_expected_win_rate(char_cfg), 0.50, places=6)
        self.assertAlmostEqual(engine.get_expected_up_pulls(char_cfg), 81.15, delta=0.1)
        # 鸣潮武器池 100% 不歪（无大小保底机制）
        self.assertIsNone(engine.get_expected_win_rate(weapon_cfg))
        self.assertIsNone(engine.get_expected_up_pulls(weapon_cfg))

        # 新手池 50 抽硬保底
        e_novice = engine.get_expected_pulls(WUWA_NOVICE_POOL_CONFIG)
        self.assertLess(e_novice, 50.0)
        self.assertGreater(e_novice, 35.0)

    def test_simulator_wuwa_convergence(self) -> None:
        sim = GachaSimulator(rng=random.Random(2026))
        for pool in (Pool.CHARACTER, Pool.WEAPON, Pool.STANDARD_CHARACTER, Pool.STANDARD_WEAPON):
            res = sim.pull("wuwa", pool, 80)
            self.assertTrue(res.has_gold)

        # 角色池 50,000 抽收敛性验证（单金约 54.1 抽，小保底不歪率约 50%）
        char_summary = sim.simulate_batch("wuwa", Pool.CHARACTER, 50_000, rng=random.Random(777))
        avg_gold = (50_000 - char_summary.remaining_pity) / char_summary.gold_count
        self.assertAlmostEqual(avg_gold, 54.10, delta=2.0)
        win_rate = char_summary.small_win_count / char_summary.small_pity_count
        self.assertAlmostEqual(win_rate, 0.50, delta=0.06)
        self.assertEqual(char_summary.radiance_count, 0)

        # 武器池 50,000 抽验证（100% 不歪，up_count == gold_count）
        wp_summary = sim.simulate_batch("wuwa", Pool.WEAPON, 50_000, rng=random.Random(888))
        self.assertEqual(wp_summary.up_count, wp_summary.gold_count)
        self.assertEqual(wp_summary.small_pity_count, 0)

    def test_url_parsing_and_log_extraction(self) -> None:
        cn_url = (
            "https://aki-gm-resources.aki-game.com/aki/gacha/index.html#/record"
            "?svr_id=76402e5b20be2c39f095a152090afddc&player_id=100123456"
            "&lang=zh-Hans&gacha_id=100001&gacha_type=1&svr_area=cn"
            "&record_id=abc123def&resources_id=res999"
        )
        global_url = (
            "https://aki-gm-resources-oversea.aki-game.net/aki/gacha/index.html#/record"
            "?svr_id=10cd7254d57e58ae560b15d51e34b4c8&player_id=900888777"
            "&lang=en&record_id=xyz789&resources_id=res888"
        )

        self.assertEqual(normalize_wuwa_url(f'  "{cn_url}"  '), cn_url)
        self.assertEqual(probe_uid(cn_url), "100123456")

        cn_params = parse_wuwa_url_params(cn_url)
        self.assertIsNotNone(cn_params)
        self.assertEqual(get_api_endpoint(cn_params), CN_API_ENDPOINT)

        global_params = parse_wuwa_url_params(global_url)
        self.assertIsNotNone(global_params)
        self.assertEqual(global_params["svr_area"], "global")
        self.assertEqual(get_api_endpoint(global_params), GLOBAL_API_ENDPOINT)

        # 缺少必要参数应拒绝
        self.assertIsNone(normalize_wuwa_url("https://aki-gm-resources.aki-game.com/aki/gacha/index.html#/record?player_id=1"))

        # 从模拟 Client.log 提取链接（最新在前、自动去重）
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "Client" / "Saved" / "Logs"
            log_dir.mkdir(parents=True)
            log_file = log_dir / "Client.log"
            log_file.write_text(
                f'[2026.01.01] OpenUrl: {{"url":"{cn_url}"}}\n'
                f"[2026.01.02] OpenUrl: ({global_url}),\n"
                f"[2026.01.03] OpenUrl: {cn_url}\n",
                encoding="utf-8",
            )
            urls = extract_urls_from_log_file(log_file)
            self.assertEqual(urls, [cn_url, global_url])

            found = find_wuwa_urls_local(custom_dir=tmp)
            self.assertEqual([u for _, u in found], [cn_url, global_url])

            # 验证新版 XOR 混淆 Client.log 自动解密（奇字节 ^ 0xA5，偶字节 ^ 0xEF）
            plain_payload = f"BOM[2026.05.01] OpenUrl: {cn_url}\n".encode("utf-8")
            encode_table = bytes((b ^ 0xEF) if (b & 1) else (b ^ 0xA5) for b in range(256))
            obfuscated = plain_payload[:3] + plain_payload[3:].translate(encode_table)
            self.assertEqual(decode_wuwa_log_bytes(obfuscated), plain_payload)

            enc_log = Path(tmp) / "Client_xor.log"
            enc_log.write_bytes(obfuscated)
            self.assertEqual(extract_urls_from_log_file(enc_log), [cn_url])

            # 验证当 Client.log 不含链接时，自动回退读取 KRSDKWebView/debug.log
            log_file.write_text("no gacha link here\n", encoding="utf-8")
            wv_dir = (
                Path(tmp)
                / "Client"
                / "Binaries"
                / "Win64"
                / "ThirdParty"
                / "KrPcSdk_Mainland"
                / "KRSDKRes"
                / "KRSDKWebView"
            )
            wv_dir.mkdir(parents=True)
            (wv_dir / "debug.log").write_text(f'load url="{global_url}"\n', encoding="utf-8")
            found_fallback = find_wuwa_urls_local(custom_dir=tmp)
            self.assertEqual([u for _, u in found_fallback], [global_url])

    def test_fetcher_reverses_api_order_and_merges(self) -> None:
        cn_url = (
            "https://aki-gm-resources.aki-game.com/aki/gacha/index.html#/record"
            "?svr_id=srv1&player_id=100123456&lang=zh-Hans&svr_area=cn"
            "&record_id=rec1&resources_id=res1"
        )

        def fake_post(endpoint, payload, timeout=15.0):
            del endpoint, timeout
            if payload["cardPoolType"] == 1:
                # 官方接口返回倒序（最新在前）
                return {
                    "code": 0,
                    "message": "success",
                    "data": [
                        {
                            "cardPoolType": "角色活动唤取",
                            "resourceId": 1304,
                            "qualityLevel": 5,
                            "resourceType": "角色",
                            "name": "今汐",
                            "count": 1,
                            "time": "2026-03-02 12:00:00",
                        },
                        {
                            "cardPoolType": "角色活动唤取",
                            "resourceId": 21010013,
                            "qualityLevel": 3,
                            "resourceType": "武器",
                            "name": "远行者长刃",
                            "count": 1,
                            "time": "2026-03-01 12:00:00",
                        },
                    ],
                }
            if payload["cardPoolType"] == 7:
                raise FetchError("unsupported cardPoolType")
            return {"code": 0, "message": "success", "data": []}

        with patch("games.wuwa.fetcher._post_query", side_effect=fake_post), patch(
            "games.wuwa.fetcher.time.sleep"
        ):
            res = fetch_all_pools(cn_url)

        self.assertEqual(res.uid, "100123456")
        self.assertEqual(len(res.records), 2)
        # 应反转为时间升序（最早在前）
        self.assertEqual([r.name for r in res.records], ["远行者长刃", "今汐"])
        self.assertEqual([r.pool_type for r in res.records], ["1", "1"])

        adapter = get_adapter("wuwa")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            _, total1, added1 = merge_and_save_account(
                "wuwa", res.uid, res.records, merge_fn=adapter.merge_records, data_dir=tmp_dir
            )
            _, total2, added2 = merge_and_save_account(
                "wuwa", res.uid, res.records, merge_fn=adapter.merge_records, data_dir=tmp_dir
            )
            self.assertEqual((total1, added1), (2, 2))
            self.assertEqual((total2, added2), (2, 0))

    def test_importer_and_exporter_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1. 导入 WWGF 格式
            wwgf_path = tmp_dir / "wwgf.json"
            wwgf_payload = {
                "info": {"uid": "20001", "lang": "zh-Hans", "region_time_zone": 8},
                "list": [
                    {
                        "gacha_type": "1",
                        "time": "2026-01-01 10:00:00",
                        "name": "维里奈",
                        "item_type": "角色",
                        "rank_type": "5",
                    },
                    {
                        "gacha_type": "1",
                        "time": "2026-01-02 10:00:00",
                        "name": "今汐",
                        "item_type": "角色",
                        "rank_type": "5",
                    },
                ],
            }
            wwgf_path.write_text(json.dumps(wwgf_payload, ensure_ascii=False), encoding="utf-8")
            r1 = import_wuwa_file(str(wwgf_path), data_dir=tmp_dir)
            self.assertEqual((r1[0][0], r1[0][2], r1[0][3]), ("20001", 2, 2))

            # 2. 导入倒序 WuWa Tracker / 官方字段风格 JSON（重叠 + 新增 1 条）
            tracker_path = tmp_dir / "tracker.json"
            tracker_payload = {
                "playerId": "20001",
                "pulls": [
                    {
                        "cardPoolType": "角色活动唤取",
                        "time": "2026-01-03 10:00:00",
                        "name": "长离",
                        "resourceType": "角色",
                        "qualityLevel": 5,
                    },
                    {
                        "cardPoolType": "角色活动唤取",
                        "time": "2026-01-02 10:00:00",
                        "name": "今汐",
                        "resourceType": "角色",
                        "qualityLevel": 5,
                    },
                ],
            }
            tracker_path.write_text(json.dumps(tracker_payload, ensure_ascii=False), encoding="utf-8")
            r2 = import_wuwa_file(str(tracker_path), data_dir=tmp_dir)
            self.assertEqual((r2[0][0], r2[0][2], r2[0][3]), ("20001", 3, 1))

            account = load_account_data("wuwa", "20001", data_dir=tmp_dir)
            self.assertIsNotNone(account)
            self.assertEqual([r.name for r in account.records], ["维里奈", "今汐", "长离"])

            # 3. 导出 WWGF 并往返导入到新目录
            out_path = tmp_dir / "exported_wwgf.json"
            export_wwgf_file(account, out_path)
            round_dir = tmp_dir / "round"
            r3 = import_wuwa_file(str(out_path), data_dir=round_dir)
            self.assertEqual((r3[0][0], r3[0][2], r3[0][3]), ("20001", 3, 3))

    def test_analyzer_and_calibration(self) -> None:
        # 角色池：起点已垫 10 抽，先歪维里奈 -> 大保底出今汐 -> 小保底不歪出守岸人
        char_recs = [
            _ww_rec("1", "2026-01-01 10:00:00", "维里奈", "5", "角色"),
            _ww_rec("1", "2026-01-02 10:00:00", "今汐", "5", "角色"),
            _ww_rec("1", "2026-01-03 10:00:00", "守岸人", "5", "角色"),
        ]
        char_cal = CharacterCalibration(configured=True, initial_pity=10, initial_guaranteed=False)
        char_state = build_character_pool_state(char_recs, char_cal)
        self.assertEqual(len(char_state.history), 3)
        self.assertEqual(char_state.history[0].pity_used, 11)
        self.assertFalse(char_state.history[0].is_up)
        self.assertTrue(char_state.history[0].was_small_pity)
        self.assertTrue(char_state.history[1].is_up)
        self.assertFalse(char_state.history[1].was_small_pity)
        self.assertTrue(char_state.history[2].is_up)
        self.assertTrue(char_state.history[2].was_small_pity)

        # 武器活动池：100% 不歪
        wp_recs = [_ww_rec("2", "2026-01-05 10:00:00", "时和岁稔", "5", "武器")]
        wp_state = build_simple_pool_state(wp_recs, initial_pity=20, gold_tag="限定UP·不歪")
        self.assertEqual(wp_state.history[0].pity_used, 21)
        self.assertTrue(wp_state.history[0].is_up)

        # 校准读写与重置
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cal = AccountCalibration(
                uid="30001",
                character=char_cal,
                weapon=SimplePityCalibration(configured=True, initial_pity=20),
                standard_char=SimplePityCalibration(configured=True, initial_pity=5),
                standard_weapon=SimplePityCalibration(configured=True, initial_pity=15),
            )
            save_calibration(cal, data_dir=tmp_dir)
            loaded = load_calibration("30001", data_dir=tmp_dir)
            self.assertEqual(loaded.character.initial_pity, 10)
            self.assertEqual(loaded.weapon.initial_pity, 20)
            self.assertEqual(loaded.standard_char.initial_pity, 5)
            self.assertEqual(loaded.standard_weapon.initial_pity, 15)
            self.assertTrue(reset_calibration("30001", data_dir=tmp_dir))
            self.assertFalse(load_calibration("30001", data_dir=tmp_dir).character.configured)

        # 全报告输出冒烟（含 3.0 共生武装常驻武器与新手池）
        acc = AccountData(
            game_id="wuwa",
            uid="30001",
            records=char_recs
            + wp_recs
            + [
                _ww_rec("3", "2026-01-06 10:00:00", "安可", "5", "角色"),
                _ww_rec("4", "2026-01-07 10:00:00", "千古洑流", "5", "武器"),
                _ww_rec("4", "2026-01-08 10:00:00", "相位涟漪", "5", "武器"),
                _ww_rec("5", "2026-01-09 10:00:00", "卡卡罗", "5", "角色"),
            ],
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            print_account_report(acc, calibration=cal)
        out = buf.getvalue()
        self.assertIn("鸣潮账号抽卡总览", out)
        self.assertIn("星声", out)
        self.assertIn("角色活动唤取 (1)", out)
        self.assertIn("武器活动唤取 (2)", out)
        self.assertIn("100% 必出当期 UP 武器", out)
        self.assertIn("常驻五星共鸣者图鉴进度: 1/5 位", out)
        self.assertIn("常驻五星武器图鉴进度: 2/10 把", out)
        self.assertIn("新手唤取 (5)", out)


if __name__ == "__main__":
    unittest.main()
