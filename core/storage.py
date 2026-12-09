"""按游戏隔离的统一本地持久化层与通用记录合并策略。

目录结构：
- data/<game_id>/records_<uid>.json      统一格式的账号抽卡记录
- data/<game_id>/calibration_<uid>.json  侧车校准配置
"""

import json
import time
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.models import AccountData, GachaRecord


SCHEMA_VERSION = 1
DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"

MergeFn = Callable[[List[GachaRecord], List[GachaRecord]], Tuple[List[GachaRecord], int]]


def _sanitize_uid(uid: str) -> str:
    safe_uid = "".join(ch for ch in str(uid) if ch.isalnum())
    if not safe_uid:
        raise ValueError(f"无效的 UID: {uid}")
    return safe_uid


def _sanitize_game_id(game_id: str) -> str:
    safe_id = "".join(ch for ch in str(game_id) if ch.isalnum() or ch in ("_", "-"))
    if not safe_id:
        raise ValueError(f"无效的游戏 ID: {game_id}")
    return safe_id


def game_data_dir(game_id: str, data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    return data_dir / _sanitize_game_id(game_id)


def records_path(game_id: str, uid: str, data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    return game_data_dir(game_id, data_dir) / f"records_{_sanitize_uid(uid)}.json"


def calibration_path(game_id: str, uid: str, data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    return game_data_dir(game_id, data_dir) / f"calibration_{_sanitize_uid(uid)}.json"


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(path)
    return path


def list_saved_uids(game_id: str, data_dir: Path = DEFAULT_DATA_DIR) -> List[str]:
    """列出指定游戏本地已保存的所有账号 UID。"""
    gdir = game_data_dir(game_id, data_dir)
    if not gdir.is_dir():
        return []
    uids: List[str] = []
    for path in sorted(gdir.glob("records_*.json")):
        uid = path.stem[len("records_") :]
        if uid:
            uids.append(uid)
    return uids


def load_account_data(
    game_id: str,
    uid: str,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Optional[AccountData]:
    """读取指定游戏和 UID 的本地抽卡账号数据。"""
    path = records_path(game_id, uid, data_dir)
    if not path.is_file():
        return None

    raw = json.loads(path.read_text(encoding="utf-8"))
    records = [
        GachaRecord.from_dict(item)
        for item in raw.get("records", [])
        if isinstance(item, dict)
    ]
    return AccountData(
        game_id=str(raw.get("game_id", game_id)),
        uid=str(raw.get("uid", uid)),
        lang=str(raw.get("lang", "zh-cn")),
        timezone=int(raw.get("timezone", 8)),
        records=records,
        updated_at=int(raw.get("updated_at", 0)),
    )


def save_account_data(
    account: AccountData,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Path:
    """原子保存账号抽卡数据。"""
    now_ts = int(time.time())
    account.updated_at = now_ts
    payload = {
        "schema_version": SCHEMA_VERSION,
        "game_id": account.game_id,
        "uid": str(account.uid),
        "lang": account.lang,
        "timezone": int(account.timezone),
        "updated_at": now_ts,
        "records": [rec.to_dict() for rec in account.records],
    }
    return _atomic_write_json(records_path(account.game_id, account.uid, data_dir), payload)


def merge_records_by_id(
    existing: List[GachaRecord],
    incoming: List[GachaRecord],
) -> Tuple[List[GachaRecord], int]:
    """按官方 record_id 去重合并（保留已有记录，新增记录按 ID 升序排列）。"""
    merged_map: Dict[str, GachaRecord] = {}
    for rec in existing:
        if rec.record_id:
            merged_map[rec.record_id] = rec

    before_count = len(merged_map)
    for rec in incoming:
        if rec.record_id and rec.record_id not in merged_map:
            merged_map[rec.record_id] = rec

    merged = sorted(
        merged_map.values(),
        key=lambda r: (0, int(r.record_id)) if r.record_id.isdigit() else (1, r.record_id),
    )
    return merged, len(merged) - before_count


def _record_fingerprint(rec: GachaRecord) -> Tuple[str, str, str, str]:
    return (rec.time, rec.name, rec.rank_type, rec.item_type)


def _find_subsequence(haystack: List[Any], needle: List[Any]) -> Optional[int]:
    """查找 needle 在 haystack 中作为连续子序列首次出现的起始位置。"""
    n, m = len(haystack), len(needle)
    if m == 0:
        return 0
    if m > n:
        return None
    for idx in range(n - m + 1):
        if haystack[idx : idx + m] == needle:
            return idx
    return None


def merge_records_by_overlap(
    existing: List[GachaRecord],
    incoming: List[GachaRecord],
) -> Tuple[List[GachaRecord], int]:
    """按卡池序列重叠对齐合并（适用于无官方记录 ID 的游戏，如鸣潮）。

    假设同一卡池内的传入列表已按时间升序（从最早到最新）排列；
    已有记录的 record_id 会原样保留，仅给新增且缺少 record_id 的记录分配递增序号。
    """
    existing_by_pool: Dict[str, List[GachaRecord]] = defaultdict(list)
    incoming_by_pool: Dict[str, List[GachaRecord]] = defaultdict(list)
    pool_order: List[str] = []

    for rec in existing:
        if rec.pool_type not in existing_by_pool:
            pool_order.append(rec.pool_type)
        existing_by_pool[rec.pool_type].append(rec)

    for rec in incoming:
        if rec.pool_type not in existing_by_pool and rec.pool_type not in incoming_by_pool:
            pool_order.append(rec.pool_type)
        incoming_by_pool[rec.pool_type].append(rec)

    max_numeric_id = max(
        (int(r.record_id) for r in existing if r.record_id.isdigit()),
        default=0,
    )
    used_ids = {r.record_id for r in existing if r.record_id}

    merged_with_order: List[Tuple[str, str, int, GachaRecord]] = []
    total_added = 0

    for pool_type in pool_order:
        ex_pool = existing_by_pool.get(pool_type, [])
        in_pool = incoming_by_pool.get(pool_type, [])

        if not ex_pool:
            combined_pool = list(in_pool)
            pool_added = len(in_pool)
        elif not in_pool:
            combined_pool = list(ex_pool)
            pool_added = 0
        else:
            ex_fps = [_record_fingerprint(r) for r in ex_pool]
            in_fps = [_record_fingerprint(r) for r in in_pool]

            if _find_subsequence(ex_fps, in_fps) is not None:
                combined_pool = list(ex_pool)
                pool_added = 0
            else:
                sup_pos = _find_subsequence(in_fps, ex_fps)
                if sup_pos is not None:
                    combined_pool = (
                        list(in_pool[:sup_pos])
                        + list(ex_pool)
                        + list(in_pool[sup_pos + len(ex_pool) :])
                    )
                    pool_added = len(in_pool) - len(ex_pool)
                else:
                    # 最长后缀-前缀重叠（常规增量拉取：新记录追加在尾部）
                    suffix_prefix_k = 0
                    max_k = min(len(ex_fps), len(in_fps))
                    for k in range(max_k, 0, -1):
                        if ex_fps[-k:] == in_fps[:k]:
                            suffix_prefix_k = k
                            break

                    if suffix_prefix_k > 0:
                        combined_pool = list(ex_pool) + list(in_pool[suffix_prefix_k:])
                        pool_added = len(in_pool) - suffix_prefix_k
                    else:
                        # 最长前缀-后缀重叠（补导入更早期记录：旧记录插入在头部）
                        prefix_suffix_k = 0
                        for k in range(max_k, 0, -1):
                            if ex_fps[:k] == in_fps[-k:]:
                                prefix_suffix_k = k
                                break

                        if prefix_suffix_k > 0:
                            combined_pool = list(in_pool[:-prefix_suffix_k]) + list(ex_pool)
                            pool_added = len(in_pool) - prefix_suffix_k
                        else:
                            # 完全不重叠的两段历史窗口，按时间先后拼接
                            if in_pool[-1].time <= ex_pool[0].time:
                                combined_pool = list(in_pool) + list(ex_pool)
                            else:
                                combined_pool = list(ex_pool) + list(in_pool)
                            pool_added = len(in_pool)

        total_added += pool_added
        ex_id_set = {id(r) for r in ex_pool}
        for idx_in_pool, rec in enumerate(combined_pool):
            final_rec = rec
            if id(rec) not in ex_id_set:
                if not rec.record_id or rec.record_id in used_ids:
                    max_numeric_id += 1
                    new_id = str(max_numeric_id)
                    used_ids.add(new_id)
                    final_rec = replace(rec, record_id=new_id)
                else:
                    used_ids.add(rec.record_id)
            merged_with_order.append((final_rec.time, final_rec.pool_type, idx_in_pool, final_rec))

    merged_with_order.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in merged_with_order], total_added


def merge_and_save_account(
    game_id: str,
    uid: str,
    incoming: List[GachaRecord],
    merge_fn: MergeFn = merge_records_by_id,
    lang: str = "zh-cn",
    timezone: int = 8,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Tuple[Path, int, int]:
    """加载旧账号（若有）、执行合并并原子落盘，返回 (路径, 总条数, 新增条数)。"""
    existing_account = load_account_data(game_id, uid, data_dir=data_dir)
    if existing_account:
        existing_records = existing_account.records
        final_lang = existing_account.lang or lang
        final_tz = existing_account.timezone
    else:
        existing_records = []
        final_lang = lang
        final_tz = timezone

    merged_records, added_count = merge_fn(existing_records, incoming)
    account = AccountData(
        game_id=game_id,
        uid=str(uid),
        lang=final_lang,
        timezone=final_tz,
        records=merged_records,
    )
    saved_path = save_account_data(account, data_dir=data_dir)
    return saved_path, len(merged_records), added_count


def load_calibration_raw(
    game_id: str,
    uid: str,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Optional[Dict[str, Any]]:
    """读取指定游戏和 UID 的原始校准 JSON；不存在或解析失败返回 None。"""
    path = calibration_path(game_id, uid, data_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def save_calibration_raw(
    game_id: str,
    uid: str,
    payload: Dict[str, Any],
    data_dir: Path = DEFAULT_DATA_DIR,
) -> Path:
    """原子写入指定游戏和 UID 的校准 JSON。"""
    return _atomic_write_json(calibration_path(game_id, uid, data_dir), payload)


def reset_calibration_file(
    game_id: str,
    uid: str,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> bool:
    """删除指定游戏和 UID 的校准文件，返回是否实际删除了文件。"""
    path = calibration_path(game_id, uid, data_dir)
    if path.is_file():
        path.unlink()
        return True
    return False


def settings_path(data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    return data_dir / "settings.json"


def load_last_game_id(data_dir: Path = DEFAULT_DATA_DIR) -> Optional[str]:
    """读取上次选择的游戏 ID；不存在或格式异常时返回 None。"""
    path = settings_path(data_dir)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            val = str(raw.get("last_game_id", "")).strip()
            return val or None
    except (OSError, json.JSONDecodeError):
        return None
    return None


def save_last_game_id(game_id: str, data_dir: Path = DEFAULT_DATA_DIR) -> Path:
    """原子保存上次选择的游戏 ID。"""
    return _atomic_write_json(
        settings_path(data_dir),
        {"last_game_id": _sanitize_game_id(game_id)},
    )
