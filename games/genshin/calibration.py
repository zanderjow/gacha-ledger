"""原神本地校准配置管理与交互向导（侧车文件 data/genshin/calibration_<uid>.json）。

用于补全官方 API 无法提供或被截断的历史信息：
- 角色池：起点已垫水位、起点大保底状态、起点捕获明光计数、单次触发捕获明光的记录 ID；
- 武器池：起点已垫水位、起点命定值状态、每次出金的定轨结果标注；
- 常驻池：起点已垫水位。
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Set

from core.cli_utils import prompt_bool, prompt_int
from core.models import AccountData, GachaRecord
from core.storage import (
    DEFAULT_DATA_DIR,
    load_calibration_raw,
    reset_calibration_file,
    save_calibration_raw,
)
from games.genshin.config import GAME_ID


# 武器池单金定轨结果枚举值
WEAPON_OUTCOME_WIN = "win"                # 0/1 小保底直出定轨（不歪）
WEAPON_OUTCOME_LOSS_UP = "loss_up"        # 0/1 歪了另一把当期 UP（命定值 -> 1/1）
WEAPON_OUTCOME_LOSS_STD = "loss_std"      # 0/1 歪了常驻五星武器（命定值 -> 1/1）
WEAPON_OUTCOME_GUARANTEED = "guaranteed"  # 1/1 满定轨必出定轨（命定值 -> 0/1）

VALID_WEAPON_OUTCOMES: Set[str] = {
    WEAPON_OUTCOME_WIN,
    WEAPON_OUTCOME_LOSS_UP,
    WEAPON_OUTCOME_LOSS_STD,
    WEAPON_OUTCOME_GUARANTEED,
}


@dataclass
class CharacterCalibration:
    initial_pity: int = 0
    initial_guaranteed: bool = False
    initial_radiance_counter: int = 1
    radiance_ids: List[str] = field(default_factory=list)
    last_reviewed_id: str = ""
    configured: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "configured": self.configured,
            "initial_pity": self.initial_pity,
            "initial_guaranteed": self.initial_guaranteed,
            "initial_radiance_counter": self.initial_radiance_counter,
            "radiance_ids": list(dict.fromkeys(self.radiance_ids)),
            "last_reviewed_id": self.last_reviewed_id,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CharacterCalibration":
        last_id = str(data.get("last_reviewed_id", "")).strip()
        return cls(
            configured=bool(data.get("configured", False)),
            initial_pity=max(0, min(89, int(data.get("initial_pity", 0)))),
            initial_guaranteed=bool(data.get("initial_guaranteed", False)),
            initial_radiance_counter=max(0, min(3, int(data.get("initial_radiance_counter", 1)))),
            radiance_ids=[str(x) for x in data.get("radiance_ids", []) if str(x).isdigit()],
            last_reviewed_id=last_id if last_id.isdigit() else "",
        )


@dataclass
class WeaponCalibration:
    initial_pity: int = 0
    initial_guaranteed: bool = False
    gold_outcomes: Dict[str, str] = field(default_factory=dict)
    configured: bool = False

    def to_dict(self) -> Dict[str, Any]:
        clean_outcomes = {
            str(k): v for k, v in self.gold_outcomes.items() if v in VALID_WEAPON_OUTCOMES
        }
        return {
            "configured": self.configured,
            "initial_pity": self.initial_pity,
            "initial_guaranteed": self.initial_guaranteed,
            "gold_outcomes": clean_outcomes,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WeaponCalibration":
        raw_outcomes = data.get("gold_outcomes") or {}
        clean_outcomes = {
            str(k): str(v) for k, v in raw_outcomes.items() if str(v) in VALID_WEAPON_OUTCOMES
        }
        return cls(
            configured=bool(data.get("configured", False)),
            initial_pity=max(0, min(79, int(data.get("initial_pity", 0)))),
            initial_guaranteed=bool(data.get("initial_guaranteed", False)),
            gold_outcomes=clean_outcomes,
        )


@dataclass
class StandardCalibration:
    initial_pity: int = 0
    configured: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "configured": self.configured,
            "initial_pity": self.initial_pity,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "StandardCalibration":
        return cls(
            configured=bool(data.get("configured", False)),
            initial_pity=max(0, min(89, int(data.get("initial_pity", 0)))),
        )


@dataclass
class AccountCalibration:
    uid: str
    character: CharacterCalibration = field(default_factory=CharacterCalibration)
    weapon: WeaponCalibration = field(default_factory=WeaponCalibration)
    standard: StandardCalibration = field(default_factory=StandardCalibration)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "uid": self.uid,
            "character": self.character.to_dict(),
            "weapon": self.weapon.to_dict(),
            "standard": self.standard.to_dict(),
        }

    @classmethod
    def from_dict(cls, uid: str, data: Dict[str, Any]) -> "AccountCalibration":
        return cls(
            uid=str(data.get("uid", uid)),
            character=CharacterCalibration.from_dict(data.get("character") or {}),
            weapon=WeaponCalibration.from_dict(data.get("weapon") or {}),
            standard=StandardCalibration.from_dict(data.get("standard") or {}),
        )


def load_calibration(uid: str, data_dir: Path = DEFAULT_DATA_DIR) -> AccountCalibration:
    """加载指定原神 UID 的校准配置；不存在时返回默认空配置。"""
    raw = load_calibration_raw(GAME_ID, uid, data_dir=data_dir)
    if raw is None:
        return AccountCalibration(uid=str(uid))
    try:
        return AccountCalibration.from_dict(uid, raw)
    except (TypeError, ValueError):
        return AccountCalibration(uid=str(uid))


def save_calibration(cal: AccountCalibration, data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    """原子写入指定原神 UID 的校准配置。"""
    return save_calibration_raw(GAME_ID, cal.uid, cal.to_dict(), data_dir=data_dir)


def reset_calibration(uid: str, data_dir: Path = DEFAULT_DATA_DIR) -> bool:
    """删除指定原神 UID 的校准文件，返回是否实际删除了文件。"""
    return reset_calibration_file(GAME_ID, uid, data_dir=data_dir)


def _calibrate_character_pool(
    cal: AccountCalibration,
    records: List[GachaRecord],
    data_dir: Path = DEFAULT_DATA_DIR,
) -> None:
    from games.genshin.analyzer import list_character_small_pity_wins

    print("\n--- 角色池校准（起点状态 + 捕获明光标记）---")
    c = cal.character
    incremental_only = False

    if c.configured:
        all_candidates = list_character_small_pity_wins(
            records, initial_pity=c.initial_pity, initial_guaranteed=c.initial_guaranteed
        )
        last_id_int = int(c.last_reviewed_id) if c.last_reviewed_id.isdigit() else 0
        pending_count = sum(1 for item in all_candidates if int(item["id"]) > last_id_int)
        print(f"检测到已有角色池校准配置（新增未确认的小保底不歪出金: {pending_count} 条）。")
        mode = input("请选择模式：[1] 仅校准新增记录（默认）  [2] 全量重新校准 > ").strip()
        incremental_only = mode != "2"

    if not incremental_only:
        print("提示：起点是指本地最早一条记录之前的状态（如果记不清，直接回车按默认值即可）。")
        c.initial_pity = prompt_int("1. 本地首抽前已垫水位 (0-89)", c.initial_pity, 0, 89)
        c.initial_guaranteed = prompt_bool("2. 本地首抽前是否正处于大保底？", c.initial_guaranteed)
        c.initial_radiance_counter = prompt_int(
            "3. 本地首抽前捕获明光初始计数 (0-3，默认 1)", c.initial_radiance_counter, 0, 3
        )

    candidates = list_character_small_pity_wins(
        records, initial_pity=c.initial_pity, initial_guaranteed=c.initial_guaranteed
    )
    existing_rad = set(c.radiance_ids)

    if incremental_only:
        last_id_int = int(c.last_reviewed_id) if c.last_reviewed_id.isdigit() else 0
        to_review = [item for item in candidates if int(item["id"]) > last_id_int]
        if not to_review:
            print("\n暂无新增需要校准的“小保底不歪”出金记录。")
            return
        print(f"\n共检测到 {len(to_review)} 条新增“小保底不歪”出金（旧记录与大保底/歪常驻已自动跳过）。")
        print("请确认每次是否触发了【捕获明光】（输入 s 可跳过剩余条目）：")
        new_rad_ids = list(c.radiance_ids)
        reviewed_up_to = c.last_reviewed_id
        for idx, item in enumerate(to_review, start=1):
            rec_id = item["id"]
            raw = input(
                f"  ({idx}/{len(to_review)}) {item['date']} | {item['name']} ({item['pity_used']}抽) "
                "是否触发捕获明光？[y/N/s] > "
            ).strip().lower()
            if raw == "s":
                break
            if raw in ("y", "yes", "1", "是") and rec_id not in existing_rad:
                new_rad_ids.append(rec_id)
            reviewed_up_to = rec_id
        c.radiance_ids = new_rad_ids
        if reviewed_up_to:
            c.last_reviewed_id = reviewed_up_to
    else:
        if candidates:
            print(f"\n共筛选出 {len(candidates)} 次“小保底不歪”出金（大保底与歪常驻已自动跳过）。")
            print("请确认每次是否触发了【捕获明光】（输入 s 可跳过剩余条目）：")
            new_rad_ids = []
            reviewed_up_to = ""
            for idx, item in enumerate(candidates, start=1):
                rec_id = item["id"]
                cur_flag = rec_id in existing_rad
                hint = "Y/n" if cur_flag else "y/N"
                raw = input(
                    f"  ({idx}/{len(candidates)}) {item['date']} | {item['name']} ({item['pity_used']}抽) "
                    f"是否触发捕获明光？[{hint}/s] > "
                ).strip().lower()
                if raw == "s":
                    for rest in candidates[idx - 1 :]:
                        if rest["id"] in existing_rad:
                            new_rad_ids.append(rest["id"])
                    break
                if raw == "":
                    if cur_flag:
                        new_rad_ids.append(rec_id)
                elif raw in ("y", "yes", "1", "是"):
                    new_rad_ids.append(rec_id)
                reviewed_up_to = rec_id
            c.radiance_ids = new_rad_ids
            if reviewed_up_to:
                c.last_reviewed_id = reviewed_up_to
        else:
            print("\n当前角色池记录中暂无“小保底不歪”出金，无需标记捕获明光。")

    c.configured = True
    path = save_calibration(cal, data_dir=data_dir)
    print(f"\n角色池校准已保存！({path})")


def _calibrate_weapon_pool(
    cal: AccountCalibration,
    records: List[GachaRecord],
    data_dir: Path = DEFAULT_DATA_DIR,
) -> None:
    from games.genshin.analyzer import list_weapon_golds

    print("\n--- 武器池校准（起点状态 + 单金定轨结果）---")
    print("提示：完成校准后，武器池将自动解锁平均每把定轨抽数、定轨不歪率与综合欧非评级。")
    w = cal.weapon
    incremental_only = False

    if w.configured:
        existing_golds = list_weapon_golds(records, initial_pity=w.initial_pity)
        pending_count = sum(1 for item in existing_golds if item["id"] not in w.gold_outcomes)
        print(f"检测到已有武器池校准配置（新增未校准的武器出金: {pending_count} 条）。")
        mode = input("请选择模式：[1] 仅校准新增记录（默认）  [2] 全量重新校准 > ").strip()
        incremental_only = mode != "2"

    if not incremental_only:
        w.initial_pity = prompt_int("1. 本地首抽前已垫水位 (0-79)", w.initial_pity, 0, 79)
        w.initial_guaranteed = prompt_bool("2. 本地首抽前是否已满命定值 (1/1)？", w.initial_guaranteed)

    golds = list_weapon_golds(records, initial_pity=w.initial_pity)
    outcomes = dict(w.gold_outcomes) if incremental_only else {}
    old_outcomes = dict(w.gold_outcomes)

    if golds:
        if incremental_only and all(item["id"] in outcomes for item in golds):
            print("\n暂无新增需要校准的武器出金记录。")
            return

        if incremental_only:
            pending_total = sum(1 for item in golds if item["id"] not in outcomes)
            print(f"\n共检测到 {pending_total} 条新增武器出金（已校准的历史记录已自动继承并推演命定值）：")
        else:
            print(f"\n共检测到 {len(golds)} 次武器池出金，按时间顺序逐条确认：")

        guaranteed = w.initial_guaranteed
        shown_idx = 0
        total_to_show = sum(1 for item in golds if (not incremental_only or item["id"] not in outcomes))

        for item in golds:
            rec_id = item["id"]
            if incremental_only and rec_id in outcomes:
                saved = outcomes[rec_id]
                if saved in (WEAPON_OUTCOME_LOSS_UP, WEAPON_OUTCOME_LOSS_STD):
                    guaranteed = True
                elif saved in (WEAPON_OUTCOME_GUARANTEED, WEAPON_OUTCOME_WIN):
                    guaranteed = False
                continue

            shown_idx += 1
            if guaranteed:
                print(
                    f"  ({shown_idx}/{total_to_show}) {item['date']} | {item['name']} ({item['pity_used']}抽) "
                    "-> 当前命定值 1/1，自动判定为【满定轨必出】"
                )
                outcomes[rec_id] = WEAPON_OUTCOME_GUARANTEED
                guaranteed = False
                continue

            if item["is_standard"]:
                print(
                    f"  ({shown_idx}/{total_to_show}) {item['date']} | {item['name']} ({item['pity_used']}抽) "
                    "-> 常驻五星，自动判定为【歪常驻（命定值 -> 1/1）】"
                )
                outcomes[rec_id] = WEAPON_OUTCOME_LOSS_STD
                guaranteed = True
                continue

            prev = old_outcomes.get(rec_id)
            default_choice = "2" if prev == WEAPON_OUTCOME_LOSS_UP else "1"
            while True:
                raw = input(
                    f"  ({shown_idx}/{total_to_show}) {item['date']} | {item['name']} ({item['pity_used']}抽)\n"
                    f"      [1] 直出定轨（不歪）  [2] 歪了另一把UP（命定值->1/1）  [默认 {default_choice}] > "
                ).strip()
                choice = raw or default_choice
                if choice == "1":
                    outcomes[rec_id] = WEAPON_OUTCOME_WIN
                    break
                if choice == "2":
                    outcomes[rec_id] = WEAPON_OUTCOME_LOSS_UP
                    guaranteed = True
                    break
                print("      请输入 1 或 2。")
        w.gold_outcomes = outcomes
    else:
        print("\n当前武器池暂无五星出金记录。")

    w.configured = True
    path = save_calibration(cal, data_dir=data_dir)
    print(f"\n武器池校准已保存！({path})")


def _calibrate_standard_pool(
    cal: AccountCalibration,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> None:
    print("\n--- 常驻池校准（起点水位）---")
    s = cal.standard
    s.initial_pity = prompt_int("本地首抽前常驻池已垫水位 (0-89)", s.initial_pity, 0, 89)
    s.configured = True
    path = save_calibration(cal, data_dir=data_dir)
    print(f"\n常驻池校准已保存！({path})")


def run_calibration_cli(
    account: AccountData,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> None:
    """运行原神账号交互式校准菜单。"""
    from games.genshin.analyzer import group_records_by_pool, print_account_report

    grouped = group_records_by_pool(account.records)
    cal = load_calibration(account.uid, data_dir=data_dir)

    while True:
        print(f"\n--- 原神账号 UID {account.uid} 校准菜单 ---")
        print(f"  [1] 校准角色池（起点水位/大保底/捕获明光）  [{'已校准' if cal.character.configured else '未校准'}]")
        print(f"  [2] 校准武器池（起点水位/定轨结果）        [{'已校准' if cal.weapon.configured else '未校准'}]")
        print(f"  [3] 校准常驻池（起点水位）                 [{'已校准' if cal.standard.configured else '未校准'}]")
        print("  [4] 查看校准后的最新统计报告")
        print("  [5] 重置并清除该账号的所有校准数据")
        print("  [0] 返回主菜单")

        sub = input("请选择 [0-5] > ").strip()
        if sub == "0" or sub == "":
            break
        elif sub == "1":
            _calibrate_character_pool(cal, grouped.get("301", []), data_dir=data_dir)
        elif sub == "2":
            _calibrate_weapon_pool(cal, grouped.get("302", []), data_dir=data_dir)
        elif sub == "3":
            _calibrate_standard_pool(cal, data_dir=data_dir)
        elif sub == "4":
            print_account_report(account, calibration=cal)
        elif sub == "5":
            if prompt_bool("确认清除该账号的所有校准配置？", False):
                reset_calibration(account.uid, data_dir=data_dir)
                cal = load_calibration(account.uid, data_dir=data_dir)
                print("已清除校准配置（原始抽卡记录不受影响）。")
        else:
            print("无效选项，请输入 0-5。")
