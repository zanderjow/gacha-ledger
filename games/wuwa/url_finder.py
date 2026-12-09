"""鸣潮抽卡记录链接解析与本地日志自动提取（支持 Windows 与 macOS 原生端）。

原理：
1. 在游戏内打开【唤取 -> 唤取记录】后，客户端会将带有鉴权参数的 H5 链接写入 Client.log；
2. 链接形如：
   https://aki-gm-resources.aki-game.com/aki/gacha/index.html#/record?svr_id=...&player_id=...&record_id=...&resources_id=...
   （国际服域名为 aki-gm-resources-oversea.aki-game.net）；
3. 支持从 Windows 游戏目录 / 注册表以及 macOS 原生客户端容器目录自动定位 Client.log，也支持手动指定目录或日志文件。
"""

import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from core.errors import UrlFindError


# 匹配 Client.log 中的鸣潮唤取记录链接（兼容国服与国际服，遇引号/括号/逗号截止）
_WUWA_URL_PATTERN = re.compile(
    r"https://aki-gm-resources[^\s\"'<>)\]},]*?/aki/gacha/index\.html[^\s\"'<>)\]},]+",
    re.IGNORECASE,
)

# 必要参数集合
_REQUIRED_PARAMS = ("player_id", "svr_id", "record_id", "resources_id")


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


def _resolve_log_from_path(base_path: Path) -> Optional[Path]:
    """给定游戏根目录、Logs 目录或 Client.log 文件路径，定位实际的 Client.log。"""
    if base_path.is_file():
        return base_path

    if not base_path.is_dir():
        return None

    rel_candidates = (
        Path("Client.log"),
        Path("Logs") / "Client.log",
        Path("Saved") / "Logs" / "Client.log",
        Path("Client") / "Saved" / "Logs" / "Client.log",
        Path("Wuthering Waves Game") / "Client" / "Saved" / "Logs" / "Client.log",
        Path("Wuthering Waves") / "Wuthering Waves Game" / "Client" / "Saved" / "Logs" / "Client.log",
    )
    for rel in rel_candidates:
        candidate = base_path / rel
        if candidate.is_file():
            return candidate
    return None


def _find_macos_log_files() -> List[Tuple[str, Path]]:
    home = Path.home()
    candidates = (
        ("macOS 国服客户端", home / "Library/Containers/com.kurogame.mingchao/Data/Library/Logs/Client/Client.log"),
        ("macOS 国际服客户端", home / "Library/Containers/com.kurogame.wutheringwaves/Data/Library/Logs/Client/Client.log"),
    )
    return [(label, p) for label, p in candidates if p.is_file()]


def _find_windows_install_dirs_from_registry() -> List[Path]:
    """尝试从 Windows 卸载注册表读取鸣潮安装路径。"""
    if sys.platform != "win32":
        return []
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return []

    found: List[Path] = []
    seen: set = set()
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
                                p = Path(install_loc.strip().strip("\"'"))
                                key = str(p).lower()
                                if key not in seen and p.is_dir():
                                    seen.add(key)
                                    found.append(p)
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
        log_file = _resolve_log_from_path(root)
        if log_file is None:
            continue
        key = str(log_file).lower()
        if key not in seen:
            seen.add(key)
            found.append((label, log_file))
    return found


def extract_urls_from_log_file(log_file: Path) -> List[str]:
    """从 Client.log 文本日志中提取所有鸣潮唤取链接（按从最新到最旧排序）。"""
    try:
        content = log_file.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        raise UrlFindError(f"读取日志文件失败 ({log_file}): {exc}") from exc

    raw_matches: List[str] = []
    for match in _WUWA_URL_PATTERN.finditer(content):
        normalized = normalize_wuwa_url(match.group(0))
        if normalized:
            raw_matches.append(normalized)

    deduped: List[str] = []
    seen: set = set()
    for url in reversed(raw_matches):
        if url not in seen:
            seen.add(url)
            deduped.append(url)
    return deduped


def find_wuwa_urls_local(custom_dir: Optional[str] = None) -> List[Tuple[str, str]]:
    """自动查找本地 Client.log 并提取候选唤取链接，返回 [(来源说明, url), ...]（最新在前）。"""
    log_files: List[Tuple[str, Path]] = []

    if custom_dir:
        custom_path = Path(custom_dir.strip().strip("\"'")).expanduser()
        resolved = _resolve_log_from_path(custom_path)
        if resolved is None:
            raise UrlFindError(
                f"在指定路径下未找到 Client.log: {custom_path}\n"
                "提示：可输入游戏安装目录（如 Wuthering Waves Game）、Logs 目录或直接拖入 Client.log 文件。"
            )
        log_files.append(("自定义路径", resolved))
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
            "未自动找到鸣潮日志文件 Client.log。\n"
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
        raise UrlFindError(
            "找到了鸣潮日志文件 Client.log，但日志中未发现唤取记录链接。\n"
            "请先在游戏中打开【唤取 -> 唤取记录】并翻看任意卡池，然后再重试。"
        )
    return results
