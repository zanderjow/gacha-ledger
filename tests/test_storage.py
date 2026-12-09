import tempfile
import unittest
from pathlib import Path

from core.models import GachaRecord
from core.storage import (
    list_saved_uids,
    load_account_data,
    load_calibration_raw,
    load_last_game_id,
    merge_and_save_account,
    merge_records_by_id,
    merge_records_by_overlap,
    reset_calibration_file,
    save_calibration_raw,
    save_last_game_id,
)


def _rec(
    record_id: str,
    pool_type: str,
    time_str: str,
    name: str,
    rank_type: str = "3",
    item_type: str = "武器",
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


class TestStorage(unittest.TestCase):
    def test_multi_game_isolation_and_calibration_raw(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            r_gs = [_rec("101", "301", "2026-01-01 10:00:00", "刻晴", "5", "角色")]
            r_ww = [_rec("", "1", "2026-01-02 10:00:00", "忌炎", "5", "共鸣者")]

            path_gs, total_gs, added_gs = merge_and_save_account(
                "genshin", "10001", r_gs, merge_fn=merge_records_by_id, data_dir=data_dir
            )
            path_ww, total_ww, added_ww = merge_and_save_account(
                "wuwa", "10001", r_ww, merge_fn=merge_records_by_overlap, data_dir=data_dir
            )

            self.assertNotEqual(path_gs, path_ww)
            self.assertEqual((total_gs, added_gs), (1, 1))
            self.assertEqual((total_ww, added_ww), (1, 1))
            self.assertEqual(list_saved_uids("genshin", data_dir=data_dir), ["10001"])
            self.assertEqual(list_saved_uids("wuwa", data_dir=data_dir), ["10001"])

            acc_gs = load_account_data("genshin", "10001", data_dir=data_dir)
            acc_ww = load_account_data("wuwa", "10001", data_dir=data_dir)
            self.assertIsNotNone(acc_gs)
            self.assertIsNotNone(acc_ww)
            self.assertEqual(acc_gs.records[0].name, "刻晴")
            self.assertEqual(acc_ww.records[0].name, "忌炎")

            save_calibration_raw("genshin", "10001", {"initial_pity": 12}, data_dir=data_dir)
            save_calibration_raw("wuwa", "10001", {"initial_pity": 34}, data_dir=data_dir)
            self.assertEqual(load_calibration_raw("genshin", "10001", data_dir=data_dir)["initial_pity"], 12)
            self.assertEqual(load_calibration_raw("wuwa", "10001", data_dir=data_dir)["initial_pity"], 34)

            self.assertTrue(reset_calibration_file("genshin", "10001", data_dir=data_dir))
            self.assertIsNone(load_calibration_raw("genshin", "10001", data_dir=data_dir))
            self.assertIsNotNone(load_calibration_raw("wuwa", "10001", data_dir=data_dir))

    def test_merge_records_by_id(self) -> None:
        existing = [
            _rec("200", "301", "2026-01-01 10:00:01", "B"),
            _rec("100", "301", "2026-01-01 10:00:00", "A"),
        ]
        incoming = [
            _rec("200", "301", "2026-01-01 10:00:01", "B_DUP"),
            _rec("300", "301", "2026-01-01 10:00:02", "C"),
        ]
        merged, added = merge_records_by_id(existing, incoming)
        self.assertEqual(added, 1)
        self.assertEqual([r.record_id for r in merged], ["100", "200", "300"])
        self.assertEqual(merged[1].name, "B")

    def test_merge_records_by_overlap_edge_cases(self) -> None:
        # 1. 空库首次导入 + 同时间戳十连（包含重复三星武器）保留顺序与数量
        ten_pull = [
            _rec("", "1", "2026-05-01 12:00:00", "长刃A"),
            _rec("", "1", "2026-05-01 12:00:00", "长刃A"),
            _rec("", "1", "2026-05-01 12:00:00", "佩枪B"),
            _rec("", "1", "2026-05-01 12:00:00", "忌炎", "5", "共鸣者"),
        ]
        merged1, added1 = merge_records_by_overlap([], ten_pull)
        self.assertEqual(added1, 4)
        self.assertEqual(len(merged1), 4)
        self.assertEqual([r.record_id for r in merged1], ["1", "2", "3", "4"])
        self.assertEqual([r.name for r in merged1], ["长刃A", "长刃A", "佩枪B", "忌炎"])

        # 2. 完全重复拉取 -> 0 新增且 ID 不变
        merged2, added2 = merge_records_by_overlap(merged1, list(ten_pull))
        self.assertEqual(added2, 0)
        self.assertEqual([r.record_id for r in merged2], ["1", "2", "3", "4"])

        # 3. 尾-头重叠增量拉取（含重复三星武器）
        inc_new = [
            _rec("", "1", "2026-05-01 12:00:00", "佩枪B"),
            _rec("", "1", "2026-05-01 12:00:00", "忌炎", "5", "共鸣者"),
            _rec("", "1", "2026-05-02 09:00:00", "长刃C"),
        ]
        merged3, added3 = merge_records_by_overlap(merged1, inc_new)
        self.assertEqual(added3, 1)
        self.assertEqual([r.name for r in merged3], ["长刃A", "长刃A", "佩枪B", "忌炎", "长刃C"])
        self.assertEqual([r.record_id for r in merged3], ["1", "2", "3", "4", "5"])

        # 4. 超集导入（既有更早记录又有更新记录）且保留已有记录 ID
        superset = [
            _rec("", "1", "2026-04-30 08:00:00", "旧武器"),
            *ten_pull,
            _rec("", "1", "2026-05-02 09:00:00", "长刃C"),
            _rec("", "1", "2026-05-03 09:00:00", "新角色", "5", "共鸣者"),
        ]
        merged4, added4 = merge_records_by_overlap(merged3, superset)
        self.assertEqual(added4, 2)
        self.assertEqual(
            [r.name for r in merged4],
            ["旧武器", "长刃A", "长刃A", "佩枪B", "忌炎", "长刃C", "新角色"],
        )
        # 原有 5 条记录的 ID 必须保持 1~5 不变（避免破坏校准 ID 引用）
        self.assertEqual([r.record_id for r in merged4[1:6]], ["1", "2", "3", "4", "5"])
        self.assertEqual(len({r.record_id for r in merged4}), 7)

        # 5. 完全不重叠的更早/更晚时间窗口拼接
        disjoint_old = [_rec("", "1", "2026-04-01 00:00:00", "远古武器")]
        merged5, added5 = merge_records_by_overlap(merged1, disjoint_old)
        self.assertEqual(added5, 1)
        self.assertEqual(merged5[0].name, "远古武器")
        self.assertEqual([r.record_id for r in merged5[1:]], ["1", "2", "3", "4"])

    def test_last_game_id_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            self.assertIsNone(load_last_game_id(data_dir=data_dir))
            save_last_game_id("genshin", data_dir=data_dir)
            self.assertEqual(load_last_game_id(data_dir=data_dir), "genshin")
            save_last_game_id("azur", data_dir=data_dir)
            self.assertEqual(load_last_game_id(data_dir=data_dir), "azur")


if __name__ == "__main__":
    unittest.main()
