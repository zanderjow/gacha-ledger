"""通用命令行交互辅助函数。"""

import sys


def setup_console_encoding() -> None:
    """尽量避免 Windows 旧版控制台输出中文或进度条字符时乱码。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def prompt_int(prompt: str, default: int, min_val: int, max_val: int) -> int:
    """提示用户输入范围内的整数，直接回车保持默认值。"""
    while True:
        raw = input(f"{prompt} [当前 {default}，直接回车保持] > ").strip()
        if raw == "":
            return default
        if raw.isdigit() and min_val <= int(raw) <= max_val:
            return int(raw)
        print(f"请输入 {min_val}~{max_val} 之间的整数。")


def prompt_bool(prompt: str, default: bool) -> bool:
    """提示用户输入布尔确认，直接回车保持默认值。"""
    hint = "Y/n" if default else "y/N"
    while True:
        raw = input(f"{prompt} [{hint}，回车保持] > ").strip().lower()
        if raw == "":
            return default
        if raw in ("y", "yes", "1", "是"):
            return True
        if raw in ("n", "no", "0", "否"):
            return False
        print("请输入 y 或 n。")
