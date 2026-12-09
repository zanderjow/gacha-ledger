"""原神官方抽卡记录 API 分页拉取器（纯标准库实现，支持增量拉取与限流重试）。"""

import json
import time
from typing import Callable, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from urllib.request import Request, urlopen

from core.errors import AuthKeyExpiredError, FetchError
from core.models import AccountData, FetchResult, GachaRecord
from games.genshin.config import GACHA_POOLS


PAGE_SIZE = 20
REQUEST_INTERVAL_SEC = 0.35
RATE_LIMIT_RETRY_SEC = 1.5
MAX_RETRIES = 3


def _build_api_url(base_url: str, gacha_type: str, page: int, end_id: str, size: int = PAGE_SIZE) -> str:
    """基于提取到的原始 URL，替换分页与卡池查询参数。"""
    parsed = urlparse(base_url)
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    params["gacha_type"] = gacha_type
    params["page"] = str(page)
    params["size"] = str(size)
    params["end_id"] = end_id
    params.setdefault("lang", "zh-cn")
    new_query = urlencode(params)
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, ""))


def _request_json(url: str, timeout: float = 15.0) -> Dict:
    """发起单次 HTTP GET 请求并解析 JSON，遇到频控(-110)自动退避重试。"""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json, text/plain, */*",
    }
    last_err: Optional[Exception] = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            req = Request(url, headers=headers)
            with urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8")
            payload = json.loads(body)
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            last_err = exc
            if attempt < MAX_RETRIES:
                time.sleep(RATE_LIMIT_RETRY_SEC * attempt)
                continue
            raise FetchError(f"网络请求失败: {exc}") from exc

        retcode = payload.get("retcode")
        message = payload.get("message", "")
        if retcode == 0:
            return payload
        if retcode == -101:
            raise AuthKeyExpiredError("抽卡链接已过期（authkey timeout），请重新在游戏中打开【祈愿 -> 历史记录】。")
        if retcode == -100:
            raise AuthKeyExpiredError("抽卡链接无效（authkey error），请检查链接是否完整。")
        if retcode == -110:
            if attempt < MAX_RETRIES:
                time.sleep(RATE_LIMIT_RETRY_SEC * attempt)
                continue
            raise FetchError("触发官方接口频率限制，请稍等几秒后重试。")

        raise FetchError(f"官方接口返回异常 (retcode={retcode}): {message}")

    raise FetchError(f"请求失败: {last_err}")


def pick_valid_url(candidates: List[Tuple[str, str]]) -> Tuple[str, str]:
    """从候选链接列表中找到最新且有效的一条（按列表顺序测试）。"""
    last_error: Optional[Exception] = None
    for source, url in candidates:
        test_url = _build_api_url(url, gacha_type="301", page=1, end_id="0", size=1)
        try:
            _request_json(test_url)
            return source, url
        except AuthKeyExpiredError as exc:
            last_error = exc
            time.sleep(0.2)
            continue
        except FetchError as exc:
            last_error = exc
            break

    if isinstance(last_error, AuthKeyExpiredError):
        raise last_error
    raise FetchError(f"未找到可用的抽卡记录链接: {last_error}")


def probe_uid(valid_url: str) -> str:
    """用 1 条轻量请求快速探测当前链接对应的 UID，以便增量拉取前读取本地水位。"""
    for pool_type in ("301", "200", "302", "500", "100"):
        api_url = _build_api_url(valid_url, gacha_type=pool_type, page=1, end_id="0", size=1)
        try:
            payload = _request_json(api_url)
            items = (payload.get("data") or {}).get("list") or []
            if items:
                uid = str(items[0].get("uid", "")).strip()
                if uid:
                    return uid
        except FetchError:
            break
    return ""


def _to_uigf_gacha_type(gacha_type: str) -> str:
    """按 UIGF 规范将角色活动祈愿-2 (400) 归并到 301。"""
    return "301" if gacha_type == "400" else gacha_type


def get_latest_ids_by_pool(account: Optional[AccountData]) -> Dict[str, int]:
    """返回本地账号各 pool_type 卡池的最大记录 id，供增量拉取早停使用。"""
    if not account:
        return {}
    latest: Dict[str, int] = {}
    for rec in account.records:
        if rec.pool_type and rec.record_id.isdigit():
            rec_id = int(rec.record_id)
            if rec_id > latest.get(rec.pool_type, 0):
                latest[rec.pool_type] = rec_id
    return latest


def fetch_all_pools(
    base_url: str,
    latest_ids_by_pool: Optional[Dict[str, int]] = None,
    incremental: bool = True,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> FetchResult:
    """分页拉取所有卡池的抽卡记录。"""
    latest_ids_by_pool = latest_ids_by_pool or {}
    parsed_qs = dict(parse_qsl(urlparse(base_url).query))
    lang = parsed_qs.get("lang", "zh-cn")

    uid = ""
    timezone = 8
    all_records: List[GachaRecord] = []

    for pool_type, pool_name in GACHA_POOLS:
        stop_id = latest_ids_by_pool.get(pool_type, 0) if incremental else 0
        page = 1
        end_id = "0"
        pool_fetched = 0

        if progress_callback:
            progress_callback(f"正在拉取 [{pool_name}] ...")

        while True:
            api_url = _build_api_url(base_url, gacha_type=pool_type, page=page, end_id=end_id)
            payload = _request_json(api_url)
            data = payload.get("data") or {}
            items = data.get("list") or []

            if "region_time_zone" in data:
                try:
                    timezone = int(data["region_time_zone"])
                except (TypeError, ValueError):
                    pass

            if not items:
                break

            hit_existing = False
            for item in items:
                item_uid = str(item.get("uid", "")).strip()
                if item_uid and not uid:
                    uid = item_uid

                item_id_str = str(item.get("id", "")).strip()
                if not item_id_str.isdigit():
                    continue
                item_id_int = int(item_id_str)

                if stop_id > 0 and item_id_int <= stop_id:
                    hit_existing = True
                    break

                raw_gacha_type = str(item.get("gacha_type", pool_type))
                all_records.append(
                    GachaRecord(
                        record_id=item_id_str,
                        pool_type=_to_uigf_gacha_type(raw_gacha_type),
                        raw_pool_type=raw_gacha_type,
                        time=str(item.get("time", "")),
                        name=str(item.get("name", "")),
                        item_type=str(item.get("item_type", "")),
                        rank_type=str(item.get("rank_type", "")),
                        item_id=str(item.get("item_id", "")),
                        count=str(item.get("count", "1")),
                    )
                )
                pool_fetched += 1

            if progress_callback and page % 5 == 0:
                progress_callback(f"  [{pool_name}] 已拉取第 {page} 页（本池累计 {pool_fetched} 条）...")

            if hit_existing or len(items) < PAGE_SIZE:
                break

            end_id = str(items[-1].get("id", "0"))
            page += 1
            time.sleep(REQUEST_INTERVAL_SEC)

        if progress_callback:
            progress_callback(f"  [{pool_name}] 完成，本次获取 {pool_fetched} 条新记录。")
        time.sleep(REQUEST_INTERVAL_SEC)

    return FetchResult(uid=uid, lang=lang, timezone=timezone, records=all_records)
