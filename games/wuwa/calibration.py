"""鸣潮本地校准配置管理与交互向导（侧车文件 data/wuwa/calibration_<uid>.json）。

用于补全官方 API 仅保留近 6 个月记录所截断的起点水位与保底状态：
- 角色活动唤取（1）：起点已垫水位（0-79）、起点是否处于大保底；
- 武器活动唤取（2）：起点已垫水位（0-79，鸣潮武器池 100% 不歪，无需定轨标注）；
- 角色常驻唤取（3）：起点已垫水位（0-79）；
- 武器常驻唤取（4）：起点已垫水位（0-79）。
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict

from core.cli_utils import prompt_bool, prompt_int
from core.models import AccountData
from core.storage import (
    DEFAULT_DATA_DIR,
    load_calibration_raw,
    reset_calibration_file,
    save_calibration_raw,
)
from games.wuwa.config import GAME_ID


@dataclass
class CharacterCalibration:
    initial_pity: int = 0
    initial_guaranteed: bool = False
    configured: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "configured": self.configured,
            "initial_pity": self.initial_pity,
            "initial_guaranteed": self.initial_guaranteed,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CharacterCalibration":
        return cls(
            configured=bool(data.get("configured", False)),
            initial_pity=max(0, min(79, int(data.get("initial_pity", 0)))),
            initial_guaranteed=bool(data.get("initial_guaranteed", False)),
        )


@dataclass
class SimplePityCalibration:
    initial_pity: int = 0
    configured: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "configured": self.configured,
            "initial_pity": self.initial_pity,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SimplePityCalibration":
        return cls(
            configured=bool(data.get("configured", False)),
            initial_pity=max(0, min(79, int(data.get("initial_pity", 0)))),
        )


@dataclass
class AccountCalibration:
    uid: str
    character: CharacterCalibration = field(default_factory=CharacterCalibration)
    weapon: SimplePityCalibration = field(default_factory=SimplePityCalibration)
    standard_char: SimplePityCalibration = field(default_factory=SimplePityCalibration)
    standard_weapon: SimplePityCalibration = field(default_factory=SimplePityCalibration)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "uid": self.uid,
            "character": self.character.to_dict(),
            "weapon": self.weapon.to_dict(),
            "standard_char": self.standard_char.to_dict(),
            "standard_weapon": self.standard_weapon.to_dict(),
        }

    @classmethod
    def from_dict(cls, uid: str, data: Dict[str, Any]) -> "AccountCalibration":
        return cls(
            uid=str(data.get("uid", uid)),
            character=CharacterCalibration.from_dict(data.get("character") or {}),
            weapon=SimplePityCalibration.from_dict(data.get("weapon") or {}),
            standard_char=SimplePityCalibration.from_dict(data.get("standard_char") or {}),
            standard_weapon=SimplePityCalibration.from_dict(data.get("standard_weapon") or {}),
        )


def load_calibration(uid: str, data_dir: Path = DEFAULT_DATA_DIR) -> AccountCalibration:
    """加载指定鸣潮 UID 的校准配置；不存在或损坏时返回默认空配置。"""
    raw = load_calibration_raw(GAME_ID, uid, data_dir=data_dir)
    if raw is None:
        return AccountCalibration(uid=str(uid))
    try:
        return AccountCalibration.from_dict(uid, raw)
    except (TypeError, ValueError):
        return AccountCalibration(uid=str(uid))


def save_calibration(cal: AccountCalibration, data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    """原子写入指定鸣潮 UID 的校准配置。"""
    return save_calibration_raw(GAME_ID, cal.uid, cal.to_dict(), data_dir=data_dir)


def reset_calibration(uid: str, data_dir: Path = DEFAULT_DATA_DIR) -> bool:
    """删除指定鸣潮 UID 的校准文件，返回是否实际删除了文件。"""
    return reset_calibration_file(GAME_ID, uid, data_dir=data_dir)


def _calibrate_character_pool(cal: AccountCalibration, data_dir: Path = DEFAULT_DATA_DIR) -> None:
    print("\n--- 角色活动唤取校准（起点水位 + 大保底状态）---")
    print("提示：起点是指本地最早一条记录之前的状态（适用于近 6 个月记录被截断的账号）。")
    c = cal.character
    c.initial_pity = prompt_int("1. 本地首抽前已垫水位 (0-79)", c.initial_pity, 0, 79)
    c.initial_guaranteed = prompt_bool("2. 本地首抽前是否正处于大保底？", c.initial_guaranteed)
    c.configured = True
    path = save_calibration(cal, data_dir=data_dir)
    print(f"\n角色活动唤取校准已保存！({path})")


def _calibrate_simple_pool(
    cal: AccountCalibration,
    target: SimplePityCalibration,
    pool_label: str,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> None:
    print(f"\n--- {pool_label}校准（起点水位）---")
    target.initial_pity = prompt_int(f"本地首抽前{pool_label}已垫水位 (0-79)", target.initial_pity, 0, 79)
    target.configured = True
    path = save_calibration(cal, data_dir=data_dir)
    print(f"\n{pool_label}校准已保存！({path})")


def run_calibration_cli(
    account: AccountData,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> None:
    """运行鸣潮账号交互式校准菜单。"""
    from games.wuwa.analyzer import print_account_report

    cal = load_calibration(account.uid, data_dir=data_dir)

    while True:
        print(f"\n--- 鸣潮账号 UID {account.uid} 校准菜单 ---")
        print(f"  [1] 校准角色活动唤取（起点水位/大保底）  [{'已校准' if cal.character.configured else '未校准'}]")
        print(f"  [2] 校准武器活动唤取（起点水位）         [{'已校准' if cal.weapon.configured else '未校准'}]")
        print(f"  [3] 校准角色常驻唤取（起点水位）         [{'已校准' if cal.standard_char.configured else '未校准'}]")
        print(f"  [4] 校准武器常驻唤取（起点水位）         [{'已校准' if cal.standard_weapon.configured else '未校准'}]")
        print("  [5] 查看校准后的最新统计报告")
        print("  [6] 重置并清除该账号的所有校准数据")
        print("  [0] 返回主菜单")

        sub = input("请选择 [0-6] > ").strip()
        if sub in ("0", ""):
            break
        elif sub == "1":
            _calibrate_character_pool(cal, data_dir=data_dir)
        elif sub == "2":
            _calibrate_simple_pool(cal, cal.weapon, "武器活动唤取", data_dir=data_dir)
        elif sub == "3":
            _calibrate_simple_pool(cal, cal.standard_char, "角色常驻唤取", data_dir=data_dir)
        elif sub == "4":
            _calibrate_simple_pool(cal, cal.standard_weapon, "武器常驻唤取", data_dir=data_dir)
        elif sub == "5":
            print_account_report(account, calibration=cal)
        elif sub == "6":
            if prompt_bool("确认清除该账号的所有校准配置？", False):
                reset_calibration(account.uid, data_dir=data_dir)
                cal = load_calibration(account.uid, data_dir=data_dir)
                print("已清除校准配置（原始抽卡记录不受影响）。")
        else:
            print("无效选项，请输入 0-6。")
