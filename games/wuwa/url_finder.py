"""鸣潮抽卡记录链接解析与本地日志自动提取（支持 Windows 与 macOS 原生端）。

原理：
1. 在游戏内打开【唤取 -> 唤取记录】后，客户端会将带有鉴权参数的 H5 链接写入：
   - Client.log（新版本 PC 端可能经过奇偶字节 XOR 混淆：奇字节 ^ 0xA5，偶字节 ^ 0xEF）
   - KRSDKWebView/debug.log（国服 KrPcSdk_Mainland / 国际服 KrPcSdk_Global，通常为明文）
2. 链接形如：
   https://aki-gm-resources.aki-game.com/aki/gacha/index.html#/record?svr_id=...&player_id=...&record_id=...&resources_id=...
   （国际服域名为 aki-gm-resources-oversea.aki-game.net）；
3. 支持从 Windows 注册表（含 MuiCache）、常见目录以及 macOS 原生客户端容器目录自动定位，
   在 Windows 上使用共享模式读取以绕过游戏运行时的文件占用，也支持手动指定目录或日志文件。
"""

import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from core.errors import UrlFindError


# 匹配日志中的鸣潮唤取记录链接（兼容国服/备用域/国际服，遇引号/括号/逗号截止）
_WUWA_URL_PATTERN = re.compile(
    r"https?://aki-gm-resources[^\s\"'<>)\]},]*?/aki/gacha/index\.html[^\s\"'<>)\]},]+",
    re.IGNORECASE,
)

# 必要参数集合
_REQUIRED_PARAMS = ("player_id", "svr_id", "record_id", "resources_id")

# 新版鸣潮 Client.log 字节奇偶 XOR 解密查表：奇字节 ^ 0xA5，偶字节 ^ 0xEF
_XOR_DECODE_TABLE = bytes((b ^ 0xA5) if (b & 1) else (b ^ 0xEF) for b in range(256))

# 游戏根目录（含 Wuthering Waves Game）下可能包含唤取链接的日志相对路径
_LOG_REL_CANDIDATES: Tuple[Path, ...] = (
    Path("Client") / "Saved" / "Logs" / "Client.log",
    Path("Client") / "Binaries" / "Win64" / "ThirdParty" / "KrPcSdk_Mainland" / "KRSDKRes" / "KRSDKWebView" / "debug.log",
    Path("Client") / "Binaries" / "Win64" / "ThirdParty" / "KrPcSdk_Mainland" / "KRSDKRes" / "KRSDKWebView" / "log" / "debug.log",
    Path("Client") / "Binaries" / "Win64" / "ThirdParty" / "KrPcSdk_Global" / "KRSDKRes" / "KRSDKWebView" / "debug.log",
    Path("Client") / "Binaries" / "Win64" / "ThirdParty" / "KrPcSdk_Global" / "KRSDKRes" / "KRSDKWebView" / "log" / "debug.log",
)


def parse_wuwa_url_params(raw_url: str) -> Optional[Dict[str, str]]:
    """解析鸣潮唤取记录链接，返回规范化参数字典；格式无效或缺少必要参数时返回 None。"""
    url = raw_url.strip().strip("\"'")
    if not url:
        return None

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None

    # 鸣潮链接参数通常位于 fragment（#/record?...），也兼容直接放在 query 的变体
    merged_qs: Dict[str, str] = {}
    if parsed.query:
        for key, vals in parse_qs(parsed.query, keep_blank_values=False).items():
            if vals:
                merged_qs[key] = vals[0].strip()

    if parsed.fragment:
        frag_query = parsed.fragment.split("?", 1)[1] if "?" in parsed.fragment else ""
        if frag_query:
            for key, vals in parse_qs(frag_query, keep_blank_values=False).items():
                if vals:
                    merged_qs[key] = vals[0].strip()

    for req_key in _REQUIRED_PARAMS:
        if not merged_qs.get(req_key):
            return None

    netloc_lower = parsed.netloc.lower()
    svr_area = merged_qs.get("svr_area", "").lower()
    if not svr_area:
        svr_area = "global" if ("oversea" in netloc_lower or netloc_lower.endswith(".net")) else "cn"

    lang = merged_qs.get("lang") or ("en" if svr_area == "global" else "zh-Hans")
    return {
        "player_id": merged_qs["player_id"],
        "svr_id": merged_qs["svr_id"],
        "record_id": merged_qs["record_id"],
        "resources_id": merged_qs["resources_id"],
        "lang": lang,
        "svr_area": svr_area,
    }


def normalize_wuwa_url(raw_url: str) -> Optional[str]:
    """清洗并校验鸣潮抽卡记录链接。"""
    url = raw_url.strip().strip("\"'")
    if not url:
        return None
    if parse_wuwa_url_params(url) is None:
        return None
    return url


def decode_wuwa_log_bytes(raw_bytes: bytes) -> bytes:
    """对新版鸣潮 XOR 混淆的 Client.log 字节流执行解密（前 3 字节原样保留）。"""
    if len(raw_bytes) <= 3:
        return raw_bytes
    return raw_bytes[:3] + raw_bytes[3:].translate(_XOR_DECODE_TABLE)


def _read_file_windows_shared(file_path: Path) -> bytes:
    """使用 Windows API CreateFileW（完整共享标志）读取游戏运行中打开的日志文件。"""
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


def _read_log_bytes(log_file: Path) -> bytes:
    if os.name == "nt":
        return _read_file_windows_shared(log_file)
    return log_file.read_bytes()


def _resolve_logs_from_path(base_path: Path) -> List[Path]:
    """给定游戏根目录、Logs 目录或单个日志文件，返回所有存在的相关日志文件。"""
    if base_path.is_file():
        return [base_path]

    if not base_path.is_dir():
        return []

    found: List[Path] = []
    seen: set = set()

    def _add_if_file(p: Path) -> None:
        if p.is_file():
            key = str(p).lower()
            if key not in seen:
                seen.add(key)
                found.append(p)

    # 若直接传入 Logs / Saved / KRSDKWebView 目录
    for direct_rel in (
        Path("Client.log"),
        Path("debug.log"),
        Path("Logs") / "Client.log",
        Path("Saved") / "Logs" / "Client.log",
        Path("log") / "debug.log",
    ):
        _add_if_file(base_path / direct_rel)

    # 若传入游戏根目录或其父目录（包含 Wuthering Waves Game）
    roots = [
        base_path,
        base_path / "Wuthering Waves Game",
        base_path / "Wuthering Waves" / "Wuthering Waves Game",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        for rel in _LOG_REL_CANDIDATES:
            _add_if_file(root / rel)

    return found


def _find_macos_log_files() -> List[Tuple[str, Path]]:
    home = Path.home()
    candidates = (
        ("macOS 国服客户端", home / "Library/Containers/com.kurogame.mingchao/Data/Library/Logs/Client/Client.log"),
        ("macOS 国际服客户端", home / "Library/Containers/com.kurogame.wutheringwaves/Data/Library/Logs/Client/Client.log"),
    )
    return [(label, p) for label, p in candidates if p.is_file()]


def _find_windows_install_dirs_from_registry() -> List[Path]:
    """尝试从 Windows MuiCache 与卸载注册表读取鸣潮实际安装路径。"""
    if sys.platform != "win32":
        return []
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return []

    found: List[Path] = []
    seen: set = set()

    def _add_dir(p: Path) -> None:
        key = str(p).lower()
        if key not in seen and p.is_dir():
            seen.add(key)
            found.append(p)

    # 1. MuiCache：精准记录曾运行过的 Client-Win64-Shipping.exe 绝对路径
    mui_path = r"Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\MuiCache"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, mui_path) as key_handle:
            idx = 0
            while True:
                try:
                    val_name, _, _ = winreg.EnumValue(key_handle, idx)
                    idx += 1
                except OSError:
                    break
                match = re.match(
                    r"^(.+?)\\Client\\Binaries\\Win64\\Client-Win64-Shipping\.exe",
                    str(val_name),
                    re.IGNORECASE,
                )
                if match:
                    _add_dir(Path(match.group(1)))
    except OSError:
        pass

    # 2. 卸载注册表
    reg_roots = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    keywords = ("wuthering waves", "鸣潮", "krlauncher")

    for root, subkey_path in reg_roots:
        try:
            with winreg.OpenKey(root, subkey_path) as parent:
                count = winreg.QueryInfoKey(parent)[0]
                for idx in range(count):
                    try:
                        sub_name = winreg.EnumKey(parent, idx)
                        with winreg.OpenKey(parent, sub_name) as item:
                            display_name = ""
                            install_loc = ""
                            try:
                                display_name = str(winreg.QueryValueEx(item, "DisplayName")[0])
                            except OSError:
                                pass
                            try:
                                install_loc = str(winreg.QueryValueEx(item, "InstallLocation")[0])
                            except OSError:
                                pass
                            hay = f"{sub_name} {display_name}".lower()
                            if install_loc and any(kw in hay for kw in keywords):
                                _add_dir(Path(install_loc.strip().strip("\"'")))
                    except OSError:
                        continue
        except OSError:
            continue
    return found


def _find_windows_log_files() -> List[Tuple[str, Path]]:
    found: List[Tuple[str, Path]] = []
    seen: set = set()

    search_roots: List[Tuple[str, Path]] = []
    for reg_dir in _find_windows_install_dirs_from_registry():
        search_roots.append(("注册表安装目录", reg_dir))

    for drive in ("C:", "D:", "E:", "F:", "G:"):
        drive_root = Path(f"{drive}\\")
        if not drive_root.exists():
            continue
        for rel in (
            "Wuthering Waves",
            "Wuthering Waves Game",
            r"Program Files\Wuthering Waves",
            r"Program Files (x86)\Wuthering Waves",
            r"Games\Wuthering Waves",
            r"WeGameApps\rail_apps\Wuthering Waves(2002137)",
        ):
            search_roots.append(("常见安装目录", drive_root / rel))

    for label, root in search_roots:
        for log_file in _resolve_logs_from_path(root):
            key = str(log_file).lower()
            if key not in seen:
                seen.add(key)
                found.append((label, log_file))

    # 按最后修改时间降序排列，优先读取最新写入的日志文件
    found.sort(key=lambda item: item[1].stat().st_mtime if item[1].is_file() else 0.0, reverse=True)
    return found


def _extract_urls_from_text(text: str) -> List[str]:
    matches: List[str] = []
    for match in _WUWA_URL_PATTERN.finditer(text):
        normalized = normalize_wuwa_url(match.group(0))
        if normalized:
            matches.append(normalized)
    return matches


def extract_urls_from_log_file(log_file: Path) -> List[str]:
    """从日志文件中提取所有鸣潮唤取链接（自动兼容明文与新版 XOR 混淆格式，最新在前）。"""
    try:
        raw_bytes = _read_log_bytes(log_file)
    except OSError as exc:
        raise UrlFindError(f"读取日志文件失败 ({log_file}): {exc}") from exc

    raw_matches = _extract_urls_from_text(raw_bytes.decode("utf-8", errors="ignore"))
    if not raw_matches:
        decoded_bytes = decode_wuwa_log_bytes(raw_bytes)
        raw_matches = _extract_urls_from_text(decoded_bytes.decode("utf-8", errors="ignore"))

    deduped: List[str] = []
    seen: set = set()
    for url in reversed(raw_matches):
        if url not in seen:
            seen.add(url)
            deduped.append(url)
    return deduped


def find_wuwa_urls_local(custom_dir: Optional[str] = None) -> List[Tuple[str, str]]:
    """自动查找本地日志（Client.log 与 KRSDKWebView/debug.log）并提取候选唤取链接。"""
    log_files: List[Tuple[str, Path]] = []

    if custom_dir:
        custom_path = Path(custom_dir.strip().strip("\"'")).expanduser()
        resolved_list = _resolve_logs_from_path(custom_path)
        if not resolved_list:
            raise UrlFindError(
                f"在指定路径下未找到 Client.log 或 debug.log: {custom_path}\n"
                "提示：可输入游戏安装目录（如 Wuthering Waves Game）、Logs 目录或直接拖入日志文件。"
            )
        resolved_list.sort(key=lambda p: p.stat().st_mtime if p.is_file() else 0.0, reverse=True)
        log_files = [("自定义路径", p) for p in resolved_list]
    elif sys.platform == "darwin":
        log_files = _find_macos_log_files()
    elif sys.platform == "win32":
        log_files = _find_windows_log_files()

    if not log_files:
        if sys.platform == "darwin":
            hint_path = "~/Library/Containers/com.kurogame.mingchao/Data/Library/Logs/Client/Client.log"
        else:
            hint_path = r"<游戏目录>\Wuthering Waves Game\Client\Saved\Logs\Client.log"
        raise UrlFindError(
            "未自动找到鸣潮日志文件（Client.log / debug.log）。\n"
            "请确认：\n"
            "  1. 已启动游戏并打开过一次【唤取 -> 唤取记录】页面；\n"
            f"  2. 或手动输入游戏安装目录 / 日志路径（常见位置: {hint_path}）；\n"
            "  3. 或在主菜单使用 [2] 直接粘贴抽卡链接。"
        )

    results: List[Tuple[str, str]] = []
    seen_urls: set = set()
    for label, log_file in log_files:
        urls = extract_urls_from_log_file(log_file)
        for url in urls:
            if url not in seen_urls:
                seen_urls.add(url)
                results.append((f"{label} ({log_file.name})", url))

    if not results:
        checked_paths = "\n".join(f"  - {p}" for _, p in log_files[:5])
        raise UrlFindError(
            "找到了鸣潮日志文件，但日志中未发现唤取记录链接。\n"
            f"已检查文件：\n{checked_paths}\n"
            "请先在游戏中打开【唤取 -> 唤取记录】并翻看任意卡池，然后再重试。"
        )
    return results
