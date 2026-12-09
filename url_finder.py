"""Windows 端自动读取原神抽卡记录链接（authkey URL）。

原理：
1. 读取 %USERPROFILE%\\AppData\\LocalLow\\miHoYo\\原神\\output_log.txt（或国际服日志），
   解析出游戏数据目录（YuanShen_Data / GenshinImpact_Data）。
2. 在 <游戏数据目录>\\webCaches\\<最新版本号>\\Cache\\Cache_Data\\data_2 中，
   复制临时副本绕过游戏运行时的文件占用锁，提取最新的抽卡历史 API 链接。
"""

import os
import re
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import urlparse, parse_qs


# 支持国服与国际服的日志路径与数据目录名
LOG_CANDIDATES: Tuple[Tuple[str, str, str], ...] = (
    ("国服", r"AppData\LocalLow\miHoYo\原神\output_log.txt", "YuanShen_Data"),
    ("国际服", r"AppData\LocalLow\miHoYo\Genshin Impact\output_log.txt", "GenshinImpact_Data"),
)

# 匹配日志中的游戏数据目录路径，例如：
# Warmup file C:/Program Files/Genshin Impact/Genshin Impact Game/YuanShen_Data/...
# Loading player data from D:/Games/Genshin Impact/YuanShen_Data/data.unity3d
_DATA_DIR_PATTERN = re.compile(
    r"([A-Za-z]:[/\\][^:\r\n\"'<>|]*?(?:YuanShen_Data|GenshinImpact_Data))",
    re.IGNORECASE,
)

# 匹配缓存中嵌入的抽卡记录 URL（国服与国际服域名均兼容）
_GACHA_URL_PATTERN = re.compile(
    rb"https://[^\x00-\x20\"'<>]+?gacha_info/api/getGachaLog\?[^\x00-\x20\"'<>]+"
)


class UrlFindError(RuntimeError):
    """获取抽卡记录链接失败时抛出的异常。"""


def _parse_version_tuple(name: str) -> Tuple[int, ...]:
    """将版本号目录名（如 '2.24.0.0'）转为可比较的整数元组。"""
    parts = re.findall(r"\d+", name)
    return tuple(int(p) for p in parts) if parts else (0,)


def find_game_data_dirs() -> List[Tuple[str, Path]]:
    """从 Windows 用户目录的原神日志中解析所有存在的游戏数据目录。"""
    user_profile = os.environ.get("USERPROFILE") or str(Path.home())
    found: List[Tuple[str, Path]] = []
    seen: set = set()

    for region_name, rel_log_path, _ in LOG_CANDIDATES:
        log_path = Path(user_profile) / Path(*rel_log_path.split("\\"))
        if not log_path.is_file():
            continue

        try:
            content = log_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        for match in _DATA_DIR_PATTERN.finditer(content):
            raw_dir = match.group(1).replace("\\", os.sep).replace("/", os.sep)
            data_dir = Path(raw_dir)
            key = str(data_dir).lower()
            if key not in seen and data_dir.is_dir():
                seen.add(key)
                found.append((region_name, data_dir))

    return found


def find_latest_cache_file(game_data_dir: Path) -> Optional[Path]:
    """在游戏数据目录下定位最新版本的 webCaches data_2 缓存文件。"""
    web_caches_dir = game_data_dir / "webCaches"
    if not web_caches_dir.is_dir():
        return None

    # 优先按版本号目录倒序查找，兼容直接在 webCaches/Cache 下的老结构
    candidates: List[Tuple[Tuple[int, ...], Path]] = []
    for entry in web_caches_dir.iterdir():
        if not entry.is_dir():
            continue
        cache_file = entry / "Cache" / "Cache_Data" / "data_2"
        if cache_file.is_file():
            candidates.append((_parse_version_tuple(entry.name), cache_file))

    direct_cache = web_caches_dir / "Cache" / "Cache_Data" / "data_2"
    if direct_cache.is_file():
        candidates.append(((0,), direct_cache))

    if not candidates:
        return None

    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def normalize_gacha_url(raw_url: str) -> Optional[str]:
    """清洗并校验抽卡记录 URL，确保包含必要参数 authkey。"""
    url = raw_url.strip().strip("\"'")
    # 去掉末尾可能附带的无关字符或片段
    if "#" in url:
        url = url.split("#", 1)[0]

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    if "getGachaLog" not in parsed.path:
        return None

    qs = parse_qs(parsed.query)
    if not qs.get("authkey"):
        return None

    return url


def _read_file_windows_shared(file_path: Path) -> bytes:
    """使用 Windows API CreateFileW（携带完整共享标志）读取被游戏进程占用的缓存文件。"""
    import ctypes
    from ctypes import wintypes

    GENERIC_READ = 0x80000000
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    FILE_SHARE_DELETE = 0x00000004
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x80
    INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE

    kernel32.ReadFile.argtypes = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    ]
    kernel32.ReadFile.restype = wintypes.BOOL

    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.CreateFileW(
        str(file_path),
        GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        None,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL,
        None,
    )
    if handle == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())

    try:
        chunks: List[bytes] = []
        buf = ctypes.create_string_buffer(65536)
        bytes_read = wintypes.DWORD(0)
        while True:
            ok = kernel32.ReadFile(handle, buf, len(buf), ctypes.byref(bytes_read), None)
            if not ok:
                raise ctypes.WinError(ctypes.get_last_error())
            if bytes_read.value == 0:
                break
            chunks.append(buf.raw[: bytes_read.value])
        return b"".join(chunks)
    finally:
        kernel32.CloseHandle(handle)


def extract_urls_from_cache_file(cache_file: Path) -> List[str]:
    """从 data_2 二进制缓存文件中提取抽卡链接（按从最新到最旧排序）。"""
    try:
        if os.name == "nt":
            raw_bytes = _read_file_windows_shared(cache_file)
        else:
            raw_bytes = cache_file.read_bytes()
    except OSError as exc:
        raise UrlFindError(
            f"读取缓存文件失败 ({cache_file}): {exc}\n"
            "提示：如果游戏仍独占锁定该文件，可先关闭游戏内的【历史记录】窗口（或先退出游戏）再重试，缓存不会丢失。"
        ) from exc

    # Chrome/CEF 磁盘缓存条目通常以 b"1/0/" 分隔，按出现顺序越靠后越新
    raw_matches: List[str] = []
    for chunk in raw_bytes.split(b"1/0/"):
        if b"getGachaLog" not in chunk:
            continue
        for match in _GACHA_URL_PATTERN.finditer(chunk):
            try:
                decoded = match.group(0).decode("ascii", errors="ignore")
            except Exception:
                continue
            normalized = normalize_gacha_url(decoded)
            if normalized:
                raw_matches.append(normalized)

    # 倒序去重，保证最新的链接排在最前面
    deduped: List[str] = []
    seen: set = set()
    for url in reversed(raw_matches):
        if url not in seen:
            seen.add(url)
            deduped.append(url)
    return deduped


def find_gacha_urls_windows(custom_data_dir: Optional[str] = None) -> List[Tuple[str, str]]:
    """自动在 Windows 上查找候选抽卡链接，返回 [(来源说明, url), ...]（最新在前）。"""
    data_dirs: List[Tuple[str, Path]] = []
    if custom_data_dir:
        p = Path(custom_data_dir.strip().strip("\"'"))
        # 兼容用户直接传游戏根目录或 YuanShen_Data 目录
        if (p / "YuanShen_Data").is_dir():
            p = p / "YuanShen_Data"
        elif (p / "GenshinImpact_Data").is_dir():
            p = p / "GenshinImpact_Data"
        if not p.is_dir():
            raise UrlFindError(f"指定的目录不存在: {p}")
        data_dirs.append(("自定义目录", p))
    else:
        data_dirs = find_game_data_dirs()
        if not data_dirs:
            raise UrlFindError(
                "未在系统日志中找到原神安装目录。\n"
                "请确认：\n"
                "  1. 当前在 Windows 系统上运行且已安装原神 PC 端；\n"
                "  2. 已启动游戏并打开过一次【祈愿 -> 历史记录】页面；\n"
                "  3. 或改用手动指定游戏目录 / 手动粘贴抽卡链接。"
            )

    results: List[Tuple[str, str]] = []
    seen_urls: set = set()
    for label, data_dir in data_dirs:
        cache_file = find_latest_cache_file(data_dir)
        if not cache_file:
            continue
        urls = extract_urls_from_cache_file(cache_file)
        for url in urls:
            if url not in seen_urls:
                seen_urls.add(url)
                results.append((f"{label} ({cache_file.parent.parent.parent.name})", url))

    if not results:
        raise UrlFindError(
            "找到了原神目录，但缓存中未发现抽卡记录链接。\n"
            "请先在游戏中打开【祈愿 -> 历史记录】并翻看几页，然后再重试。"
        )
    return results
