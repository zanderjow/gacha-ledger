"""原神 UIGF 外部文件导入与导出边界模块（兼容 UIGF v2.x / v3.0 / v4.0）。"""

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.models import AccountData, GachaRecord
from core.storage import DEFAULT_DATA_DIR, merge_and_save_account, merge_records_by_id
from games.genshin.config import GAME_ID


APP_NAME = "gacha-ledger"
APP_VERSION = "2.0.0"
UIGF_VERSION = "v4.0"


def _record_from_uigf(rec: Dict[str, Any]) -> Optional[GachaRecord]:
    """将 UIGF 单条字典转换为统一 GachaRecord。"""
    rec_id = str(rec.get("id", "")).strip()
    if not rec_id.isdigit():
        return None
    gacha_type = str(rec.get("gacha_type", "")).strip()
    uigf_gacha_type = str(rec.get("uigf_gacha_type", "")).strip()
    if not uigf_gacha_type:
        uigf_gacha_type = "301" if gacha_type == "400" else gacha_type

    return GachaRecord(
        record_id=rec_id,
        pool_type=uigf_gacha_type,
        raw_pool_type=gacha_type or uigf_gacha_type,
        time=str(rec.get("time", "")),
        name=str(rec.get("name", "")),
        item_type=str(rec.get("item_type", "")),
        rank_type=str(rec.get("rank_type", "")),
        item_id=str(rec.get("item_id", "")),
        count=str(rec.get("count", "1")),
    )


def import_uigf_file(
    file_path: str,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> List[Tuple[str, Path, int, int]]:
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
            parsed_records = [
                rec
                for item in account.get("list", [])
                if isinstance(item, dict)
                for rec in [_record_from_uigf(item)]
                if rec is not None
            ]
            path, total, added = merge_and_save_account(
                game_id=GAME_ID,
                uid=uid,
                incoming=parsed_records,
                merge_fn=merge_records_by_id,
                lang=str(account.get("lang", "zh-cn")),
                timezone=int(account.get("timezone", 8)),
                data_dir=data_dir,
            )
            results.append((uid, path, total, added))
        return results

    # 兼容旧版 UIGF v2.x / v3.0 格式（顶层 info.uid + list）
    info = raw.get("info") or {}
    uid = str(info.get("uid", "")).strip()
    raw_list = raw.get("list") or []
    if not uid and raw_list:
        uid = str(raw_list[0].get("uid", "")).strip()
    if not uid:
        raise ValueError("无法从导入的 JSON 文件中识别原神 UID（支持 UIGF v2/v3/v4 格式）。")

    parsed_records = [
        rec
        for item in raw_list
        if isinstance(item, dict)
        for rec in [_record_from_uigf(item)]
        if rec is not None
    ]
    path, total, added = merge_and_save_account(
        game_id=GAME_ID,
        uid=uid,
        incoming=parsed_records,
        merge_fn=merge_records_by_id,
        lang=str(info.get("lang", "zh-cn")),
        timezone=int(info.get("region_time_zone", 8)),
        data_dir=data_dir,
    )
    results.append((uid, path, total, added))
    return results


def export_uigf_file(account: AccountData, output_path: Path) -> Path:
    """将统一 AccountData 导出为标准 UIGF v4.0 JSON 文件（原子写入）。"""
    uigf_list = [
        {
            "uigf_gacha_type": rec.pool_type,
            "gacha_type": rec.raw_pool_type or rec.pool_type,
            "item_id": rec.item_id,
            "count": rec.count,
            "time": rec.time,
            "name": rec.name,
            "item_type": rec.item_type,
            "rank_type": rec.rank_type,
            "id": rec.record_id,
        }
        for rec in account.records
    ]
    payload = {
        "info": {
            "export_timestamp": int(time.time()),
            "export_app": APP_NAME,
            "export_app_version": APP_VERSION,
            "version": UIGF_VERSION,
        },
        "hk4e": [
            {
                "uid": str(account.uid),
                "timezone": int(account.timezone),
                "lang": account.lang,
                "list": uigf_list,
            }
        ],
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(output_path)
    return output_path
