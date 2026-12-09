"""鸣潮外部记录导入与导出模块（兼容 WWGF、UIGF-wuwa 变体及 WuWa Tracker 原始结构）。"""

import json
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.models import AccountData, GachaRecord
from core.storage import DEFAULT_DATA_DIR, merge_and_save_account, merge_records_by_overlap
from games.wuwa.config import GAME_ID, POOL_DISPLAY_NAMES, POOL_NAME_TO_TYPE


APP_NAME = "gacha-ledger"
APP_VERSION = "2.0.0"
WWGF_VERSION = "v1.0"


def _resolve_pool_type(item: Dict[str, Any]) -> Tuple[str, str]:
    """从多种外部字段名中解析规范的 cardPoolType 数字字符串与原始池类型。"""
    candidates = (
        item.get("pool_type"),
        item.get("gacha_type"),
        item.get("cardPoolType"),
        item.get("card_pool_type"),
        item.get("bannerType"),
        item.get("gacha_id"),
    )
    raw_val = ""
    for val in candidates:
        if val is not None and str(val).strip():
            raw_val = str(val).strip()
            break

    if raw_val in POOL_DISPLAY_NAMES:
        return raw_val, raw_val
    if raw_val in POOL_NAME_TO_TYPE:
        return POOL_NAME_TO_TYPE[raw_val], raw_val
    return raw_val, raw_val


def _record_from_external(item: Dict[str, Any]) -> Optional[GachaRecord]:
    """将单条 WWGF / UIGF-wuwa / WuWa Tracker 记录转换为统一 GachaRecord。"""
    pool_type, raw_pool_type = _resolve_pool_type(item)
    name = str(item.get("name", "")).strip()
    pull_time = str(item.get("time", "")).strip()
    if not pool_type or not name:
        return None

    rank_raw = item.get("rank_type")
    if rank_raw is None or str(rank_raw).strip() == "":
        rank_raw = item.get("qualityLevel")
    if rank_raw is None or str(rank_raw).strip() == "":
        rank_raw = item.get("quality_level")
    rank_type = str(rank_raw).strip() if rank_raw is not None else ""

    item_type = str(
        item.get("item_type")
        or item.get("resourceType")
        or item.get("resource_type")
        or ""
    ).strip()

    item_id = str(
        item.get("item_id")
        or item.get("resourceId")
        or item.get("resource_id")
        or ""
    ).strip()

    count = str(item.get("count", "1")).strip() or "1"

    return GachaRecord(
        record_id="",
        pool_type=pool_type,
        raw_pool_type=raw_pool_type,
        time=pull_time,
        name=name,
        item_type=item_type,
        rank_type=rank_type,
        item_id=item_id,
        count=count,
    )


def _normalize_chronological_by_pool(records: List[GachaRecord]) -> List[GachaRecord]:
    """按卡池检查时间顺序；若导入文件为倒序（最新在前），自动反转为升序以供重叠合并。"""
    by_pool: Dict[str, List[GachaRecord]] = defaultdict(list)
    pool_order: List[str] = []
    for rec in records:
        if rec.pool_type not in by_pool:
            pool_order.append(rec.pool_type)
        by_pool[rec.pool_type].append(rec)

    normalized: List[GachaRecord] = []
    for pool_type in pool_order:
        pool_recs = by_pool[pool_type]
        if len(pool_recs) >= 2 and pool_recs[0].time and pool_recs[-1].time:
            if pool_recs[0].time > pool_recs[-1].time:
                pool_recs = list(reversed(pool_recs))
        normalized.extend(pool_recs)
    return normalized


def _extract_accounts_from_payload(raw: Any) -> List[Tuple[str, str, int, List[Dict[str, Any]]]]:
    """兼容解析多种鸣潮外部 JSON 结构，返回 [(uid, lang, timezone, raw_items), ...]。"""
    if not isinstance(raw, dict):
        raise ValueError("导入文件顶层必须是 JSON 对象。")

    # 1. 多账号封装格式（如 UIGF 扩展的 "wuwa": [...]）
    if isinstance(raw.get("wuwa"), list):
        accounts: List[Tuple[str, str, int, List[Dict[str, Any]]]] = []
        for entry in raw["wuwa"]:
            if not isinstance(entry, dict):
                continue
            uid = str(entry.get("uid") or entry.get("playerId") or "").strip()
            items = entry.get("list") or entry.get("records") or entry.get("pulls") or []
            if uid and isinstance(items, list):
                accounts.append((
                    uid,
                    str(entry.get("lang", "zh-Hans")),
                    int(entry.get("timezone", 8)),
                    [x for x in items if isinstance(x, dict)],
                ))
        if accounts:
            return accounts

    # 2. 标准 WWGF / 单账号格式（info + list / records / pulls / data）
    info = raw.get("info") if isinstance(raw.get("info"), dict) else {}
    items = (
        raw.get("list")
        or raw.get("records")
        or raw.get("pulls")
        or raw.get("data")
        or []
    )
    if not isinstance(items, list):
        items = []

    uid = str(
        info.get("uid")
        or info.get("player_id")
        or info.get("playerId")
        or raw.get("uid")
        or raw.get("playerId")
        or raw.get("player_id")
        or ""
    ).strip()
    if not uid and items and isinstance(items[0], dict):
        uid = str(items[0].get("uid") or items[0].get("playerId") or "").strip()

    if not uid:
        raise ValueError(
            "无法从导入的 JSON 文件中识别鸣潮 UID（支持 WWGF、UIGF-wuwa 及 WuWa Tracker JSON 格式）。"
        )

    lang = str(info.get("lang") or raw.get("lang") or "zh-Hans")
    tz_raw = info.get("region_time_zone", info.get("timezone", raw.get("timezone", 8)))
    try:
        timezone = int(tz_raw)
    except (TypeError, ValueError):
        timezone = 8

    return [(uid, lang, timezone, [x for x in items if isinstance(x, dict)])]


def import_wuwa_file(
    file_path: str,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> List[Tuple[str, Path, int, int]]:
    """导入外部鸣潮 JSON 文件并按重叠对齐合并到本地，返回 [(uid, 保存路径, 总条数, 新增条数), ...]。"""
    src = Path(file_path.strip().strip("\"'")).expanduser()
    if not src.is_file():
        raise FileNotFoundError(f"找不到要导入的文件: {src}")

    raw = json.loads(src.read_text(encoding="utf-8"))
    accounts = _extract_accounts_from_payload(raw)
    results: List[Tuple[str, Path, int, int]] = []

    for uid, lang, timezone, raw_items in accounts:
        parsed = [
            rec
            for item in raw_items
            for rec in [_record_from_external(item)]
            if rec is not None
        ]
        normalized = _normalize_chronological_by_pool(parsed)
        path, total, added = merge_and_save_account(
            game_id=GAME_ID,
            uid=uid,
            incoming=normalized,
            merge_fn=merge_records_by_overlap,
            lang=lang,
            timezone=timezone,
            data_dir=data_dir,
        )
        results.append((uid, path, total, added))

    return results


def export_wwgf_file(account: AccountData, output_path: Path) -> Path:
    """将鸣潮统一 AccountData 导出为标准 WWGF JSON 文件（原子写入）。"""
    export_list = [
        {
            "gacha_type": rec.pool_type,
            "cardPoolType": rec.pool_type,
            "item_id": rec.item_id,
            "resourceId": rec.item_id,
            "count": rec.count,
            "time": rec.time,
            "name": rec.name,
            "item_type": rec.item_type,
            "resourceType": rec.item_type,
            "rank_type": rec.rank_type,
            "qualityLevel": int(rec.rank_type) if rec.rank_type.isdigit() else rec.rank_type,
            "id": rec.record_id,
        }
        for rec in account.records
    ]

    now_ts = int(time.time())
    payload = {
        "info": {
            "uid": str(account.uid),
            "lang": account.lang,
            "region_time_zone": int(account.timezone),
            "export_timestamp": now_ts,
            "export_app": APP_NAME,
            "export_app_version": APP_VERSION,
            "wwgf_version": WWGF_VERSION,
        },
        "list": export_list,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(output_path)
    return output_path
