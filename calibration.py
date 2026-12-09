"""本地校准配置管理（侧车文件 data/calibration_<uid>.json，不污染标准 UIGF 数据）。

用于补全官方 API 无法提供或被截断的历史信息：
- 角色池：起点已垫水位、起点大保底状态、起点捕获明光计数、单次触发捕获明光的记录 ID；
- 武器池：起点已垫水位、起点命定值状态、每次出金的定轨结果标注；
- 常驻池：起点已垫水位。
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Set

from storage import DEFAULT_DATA_DIR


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


def calibration_path(uid: str, data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    safe_uid = "".join(ch for ch in str(uid) if ch.isdigit())
    if not safe_uid:
        raise ValueError(f"无效的 UID: {uid}")
    return data_dir / f"calibration_{safe_uid}.json"


def load_calibration(uid: str, data_dir: Path = DEFAULT_DATA_DIR) -> AccountCalibration:
    """加载指定 UID 的校准配置；不存在时返回默认空配置。"""
    path = calibration_path(uid, data_dir)
    if not path.is_file():
        return AccountCalibration(uid=str(uid))
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return AccountCalibration.from_dict(uid, raw)
    except (OSError, json.JSONDecodeError, ValueError):
        return AccountCalibration(uid=str(uid))


def save_calibration(cal: AccountCalibration, data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    """原子写入指定 UID 的校准配置。"""
    data_dir.mkdir(parents=True, exist_ok=True)
    path = calibration_path(cal.uid, data_dir)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(cal.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(path)
    return path


def reset_calibration(uid: str, data_dir: Path = DEFAULT_DATA_DIR) -> bool:
    """删除指定 UID 的校准文件，返回是否实际删除了文件。"""
    path = calibration_path(uid, data_dir)
    if path.is_file():
        path.unlink()
        return True
    return False
