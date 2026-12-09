"""鸣潮官方唤取记录 API 拉取器（纯标准库实现，POST JSON 接口，支持国服与国际服）。"""

import json
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from core.errors import AuthKeyExpiredError, FetchError
from core.models import FetchResult, GachaRecord
from games.wuwa.config import ALL_GACHA_POOLS, CORE_GACHA_POOLS
from games.wuwa.url_finder import parse_wuwa_url_params


CN_API_ENDPOINT = "https://gmserver-api.aki-game2.com/gacha/record/query"
GLOBAL_API_ENDPOINT = "https://gmserver-api.aki-game2.net/gacha/record/query"

REQUEST_INTERVAL_SEC = 0.25
RETRY_BACKOFF_SEC = 1.2
MAX_RETRIES = 3


def get_api_endpoint(params: Dict[str, str]) -> str:
    """根据链接参数判断国服或国际服官方查询接口。"""
    if params.get("svr_area") == "global":
        return GLOBAL_API_ENDPOINT
    return CN_API_ENDPOINT


def _is_auth_error(code: Any, message: str) -> bool:
    if code in (-1, 401, 403):
        return True
    lower = message.lower()
    return any(tok in lower for tok in ("expire", "invalid", "recordid", "token", "auth", "过期", "失效", "参数错误"))


def _post_query(endpoint: str, payload: Dict[str, Any], timeout: float = 15.0) -> Dict[str, Any]:
    """发起单次 POST JSON 请求并校验官方返回码，网络异常自动退避重试。"""
    body_bytes = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    }
    last_err: Optional[Exception] = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            req = Request(endpoint, data=body_bytes, headers=headers, method="POST")
            with urlopen(req, timeout=timeout) as resp:
                resp_text = resp.read().decode("utf-8")
            result = json.loads(resp_text)
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            last_err = exc
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_BACKOFF_SEC * attempt)
                continue
            raise FetchError(f"网络请求失败: {exc}") from exc

        code = result.get("code")
        message = str(result.get("message", ""))
        if code == 0:
            return result
        if _is_auth_error(code, message):
            raise AuthKeyExpiredError(
                f"鸣潮抽卡链接已过期或无效 (code={code}: {message})，请重新在游戏中打开【唤取 -> 唤取记录】。"
            )
        raise FetchError(f"鸣潮官方接口返回异常 (code={code}): {message}")

    raise FetchError(f"请求失败: {last_err}")


def _build_query_payload(params: Dict[str, str], card_pool_type: str) -> Dict[str, Any]:
    return {
        "playerId": params["player_id"],
        "cardPoolId": params["resources_id"],
        "cardPoolType": int(card_pool_type),
        "serverId": params["svr_id"],
        "languageCode": params.get("lang", "zh-Hans"),
        "recordId": params["record_id"],
    }


def probe_uid(valid_url: str) -> str:
    """直接从链接参数中解析玩家 UID（player_id），无需额外网络请求。"""
    params = parse_wuwa_url_params(valid_url)
    return params["player_id"] if params else ""


def pick_valid_url(candidates: List[Tuple[str, str]]) -> Tuple[str, str]:
    """按最新优先顺序验证候选链接，返回第一条可用的 (来源说明, url)。"""
    last_error: Optional[Exception] = None
    for source, url in candidates:
        params = parse_wuwa_url_params(url)
        if not params:
            continue
        endpoint = get_api_endpoint(params)
        payload = _build_query_payload(params, "1")
        try:
            _post_query(endpoint, payload)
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
    raise FetchError(f"未找到可用的鸣潮抽卡记录链接: {last_error}")


def _record_from_api_item(pool_type: str, item: Dict[str, Any]) -> GachaRecord:
    """将鸣潮官方接口单条记录转换为统一 GachaRecord（不伪造官方 ID，交由重叠合并分配）。"""
    return GachaRecord(
        record_id="",
        pool_type=str(pool_type),
        raw_pool_type=str(item.get("cardPoolType") or pool_type),
        time=str(item.get("time", "")).strip(),
        name=str(item.get("name", "")).strip(),
        item_type=str(item.get("resourceType", "")).strip(),
        rank_type=str(item.get("qualityLevel", "")).strip(),
        item_id=str(item.get("resourceId", "")).strip(),
        count=str(item.get("count", "1")).strip() or "1",
    )


def fetch_all_pools(
    base_url: str,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> FetchResult:
    """拉取鸣潮全部卡池的抽卡记录。

    官方单次 POST 即返回对应卡池近 6 个月全量记录（按最新到最旧倒序），
    本函数会将每个卡池的记录反转为时间升序，以供 merge_records_by_overlap 精准对齐合并。
    """
    params = parse_wuwa_url_params(base_url)
    if not params:
        raise AuthKeyExpiredError("鸣潮抽卡链接格式不正确或缺少必要鉴权参数。")

    endpoint = get_api_endpoint(params)
    uid = params["player_id"]
    lang = params.get("lang", "zh-Hans")
    timezone = 8 if params.get("svr_area") == "cn" else 0
    all_records: List[GachaRecord] = []

    core_pool_codes = {code for code, _ in CORE_GACHA_POOLS}

    for pool_type, pool_name in ALL_GACHA_POOLS:
        if progress_callback:
            progress_callback(f"正在拉取 [{pool_name} (池{pool_type})] ...")

        payload = _build_query_payload(params, pool_type)
        try:
            resp = _post_query(endpoint, payload)
        except AuthKeyExpiredError:
            raise
        except FetchError:
            # 扩展池（如 7~13）在不同区服或版本下可能未开放，跳过而不中断核心卡池同步
            if pool_type not in core_pool_codes:
                time.sleep(REQUEST_INTERVAL_SEC)
                continue
            raise

        raw_items = resp.get("data") or []
        if not isinstance(raw_items, list):
            raw_items = []

        # 官方响应为倒序（最新在前），反转为升序（最早在前）供重叠合并与水位统计
        pool_records = [
            _record_from_api_item(pool_type, item)
            for item in reversed(raw_items)
            if isinstance(item, dict)
        ]
        all_records.extend(pool_records)

        if progress_callback and pool_records:
            progress_callback(f"  [{pool_name}] 获取 {len(pool_records)} 条记录。")
        time.sleep(REQUEST_INTERVAL_SEC)

    return FetchResult(uid=uid, lang=lang, timezone=timezone, records=all_records)
