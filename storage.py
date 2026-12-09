"""本地抽卡记录持久化模块（采用社区通用的 UIGF v4.0 JSON 标准）。

特性：
- 按 UID 独立保存至 data/uigf_<uid>.json；
- 支持按记录 id 去重增量合并，按时间先后（id 升序）稳定排序；
- 兼容导入外部 UIGF v4.0 以及旧版 UIGF v2.x / v3.0 JSON 文件。
"""

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


APP_NAME = "gacha-ledger"
APP_VERSION = "1.0.0"
UIGF_VERSION = "v4.0"

DEFAULT_DATA_DIR = Path(__file__).resolve().parent / "data"


def _uigf_path(uid: str, data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    safe_uid = "".join(ch for ch in str(uid) if ch.isdigit())
    if not safe_uid:
        raise ValueError(f"无效的 UID: {uid}")
    return data_dir / f"uigf_{safe_uid}.json"


def _normalize_record(rec: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """标准化单条抽卡记录字段。"""
    rec_id = str(rec.get("id", "")).strip()
    if not rec_id.isdigit():
        return None
    gacha_type = str(rec.get("gacha_type", "")).strip()
    uigf_gacha_type = str(rec.get("uigf_gacha_type", "")).strip()
    if not uigf_gacha_type:
        uigf_gacha_type = "301" if gacha_type == "400" else gacha_type

    return {
        "uigf_gacha_type": uigf_gacha_type,
        "gacha_type": gacha_type or uigf_gacha_type,
        "item_id": str(rec.get("item_id", "")),
        "count": str(rec.get("count", "1")),
        "time": str(rec.get("time", "")),
        "name": str(rec.get("name", "")),
        "item_type": str(rec.get("item_type", "")),
        "rank_type": str(rec.get("rank_type", "")),
        "id": rec_id,
    }


def list_saved_uids(data_dir: Path = DEFAULT_DATA_DIR) -> List[str]:
    """列出本地已保存的所有原神 UID。"""
    if not data_dir.is_dir():
        return []
    uids: List[str] = []
    for path in sorted(data_dir.glob("uigf_*.json")):
        stem = path.stem  # uigf_100012345
        uid = stem[len("uigf_") :]
        if uid.isdigit():
            uids.append(uid)
    return uids


def load_account_data(uid: str, data_dir: Path = DEFAULT_DATA_DIR) -> Optional[Dict[str, Any]]:
    """读取指定 UID 的本地抽卡数据，返回 hk4e 账号对象（含 uid/lang/timezone/list）。"""
    path = _uigf_path(uid, data_dir)
    if not path.is_file():
        return None

    raw = json.loads(path.read_text(encoding="utf-8"))
    for account in raw.get("hk4e", []):
        if str(account.get("uid", "")) == str(uid):
            return account
    if raw.get("hk4e"):
        return raw["hk4e"][0]
    return None


def get_latest_ids_by_pool(uid: str, data_dir: Path = DEFAULT_DATA_DIR) -> Dict[str, int]:
    """返回指定 UID 本地各 uigf_gacha_type 卡池的最大记录 id，供增量拉取使用。"""
    account = load_account_data(uid, data_dir)
    if not account:
        return {}
    latest: Dict[str, int] = {}
    for rec in account.get("list", []):
        pool = str(rec.get("uigf_gacha_type", ""))
        rec_id_str = str(rec.get("id", ""))
        if pool and rec_id_str.isdigit():
            rec_id = int(rec_id_str)
            if rec_id > latest.get(pool, 0):
                latest[pool] = rec_id
    return latest


def merge_and_save(
    uid: str,
    new_records: List[Dict[str, Any]],
    lang: str = "zh-cn",
    timezone: int = 8,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Tuple[Path, int, int]:
    """将新拉取的记录与本地记录按 id 去重合并并落盘，返回 (文件路径, 总条数, 新增条数)。"""
    data_dir.mkdir(parents=True, exist_ok=True)
    path = _uigf_path(uid, data_dir)

    existing_map: Dict[str, Dict[str, str]] = {}
    existing = load_account_data(uid, data_dir)
    if existing:
        lang = existing.get("lang", lang)
        timezone = int(existing.get("timezone", timezone))
        for rec in existing.get("list", []):
            norm = _normalize_record(rec)
            if norm:
                existing_map[norm["id"]] = norm

    before_count = len(existing_map)
    for rec in new_records:
        norm = _normalize_record(rec)
        if norm and norm["id"] not in existing_map:
            existing_map[norm["id"]] = norm

    # 按 id 升序排列（从最早一抽到最新一抽）
    merged_list = sorted(existing_map.values(), key=lambda r: int(r["id"]))
    added_count = len(merged_list) - before_count

    payload = {
        "info": {
            "export_timestamp": int(time.time()),
            "export_app": APP_NAME,
            "export_app_version": APP_VERSION,
            "version": UIGF_VERSION,
        },
        "hk4e": [
            {
                "uid": str(uid),
                "timezone": int(timezone),
                "lang": lang,
                "list": merged_list,
            }
        ],
    }

    # 先写临时文件再原子替换，避免意外中断写坏数据文件
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(path)

    return path, len(merged_list), added_count


def import_uigf_file(file_path: str, data_dir: Path = DEFAULT_DATA_DIR) -> List[Tuple[str, Path, int, int]]:
    """导入外部 UIGF JSON 文件（兼容 v4.0 与 v2.x/v3.0），返回 [(uid, 保存路径, 总条数, 新增条数), ...]。"""
    src = Path(file_path.strip().strip("\"'"))
    if not src.is_file():
        raise FileNotFoundError(f"找不到要导入的文件: {src}")

    raw = json.loads(src.read_text(encoding="utf-8"))
    results: List[Tuple[str, Path, int, int]] = []

    # UIGF v4.0 格式
    if "hk4e" in raw and isinstance(raw["hk4e"], list):
        for account in raw["hk4e"]:
            uid = str(account.get("uid", "")).strip()
            if not uid:
                continue
            path, total, added = merge_and_save(
                uid=uid,
                new_records=account.get("list", []),
                lang=account.get("lang", "zh-cn"),
                timezone=int(account.get("timezone", 8)),
                data_dir=data_dir,
            )
            results.append((uid, path, total, added))
        return results

    # 兼容旧版 UIGF v2.x / v3.0 格式（顶层 info.uid + list）
    info = raw.get("info") or {}
    uid = str(info.get("uid", "")).strip()
    records = raw.get("list") or []
    if not uid and records:
        uid = str(records[0].get("uid", "")).strip()
    if not uid:
        raise ValueError("无法从导入的 JSON 文件中识别原神 UID（支持 UIGF v2/v3/v4 格式）。")

    path, total, added = merge_and_save(
        uid=uid,
        new_records=records,
        lang=info.get("lang", "zh-cn"),
        timezone=int(info.get("region_time_zone", 8)),
        data_dir=data_dir,
    )
    results.append((uid, path, total, added))
    return results
