"""抽卡记录本地同步、统计与模拟助手（跨平台多游戏命令行入口）。"""

import sys
from pathlib import Path
from typing import Optional

from core.adapter import GameAdapter, get_adapter, list_adapters
from core.cli_utils import setup_console_encoding
from core.errors import AuthKeyExpiredError, FetchError, UrlFindError
from core.simulator import run_simulator_cli
from core.storage import (
    DEFAULT_DATA_DIR,
    list_saved_uids,
    load_account_data,
    load_last_game_id,
    merge_and_save_account,
    save_last_game_id,
)
from games import register_builtin_games


def _select_saved_uid(adapter: GameAdapter) -> Optional[str]:
    uids = list_saved_uids(adapter.game_id)
    game_dir = DEFAULT_DATA_DIR / adapter.game_id
    if not uids:
        print(f"\n本地暂无 {adapter.display_name} 的抽卡记录（数据目录: {game_dir}）。")
        hints = []
        if adapter.capabilities.auto_fetch:
            hints.append("[1] 自动拉取记录")
        if adapter.capabilities.manual_fetch:
            hints.append("[2] 手动粘贴链接同步")
        if adapter.capabilities.import_external:
            hints.append(f"[5] 导入外部 {adapter.import_format_name}")
        if hints:
            print("请先使用菜单 " + "、".join(hints) + "。")
        return None
    if len(uids) == 1:
        return uids[0]

    print(f"\n[{adapter.display_name}] 已保存的账号列表：")
    for idx, uid in enumerate(uids, start=1):
        print(f"  [{idx}] UID: {uid}")
    choice = input("请选择账号序号（直接回车取消）> ").strip()
    if not choice:
        return None
    if not choice.isdigit() or not (1 <= int(choice) <= len(uids)):
        print("序号无效。")
        return None
    return uids[int(choice) - 1]


def _sync_with_url(adapter: GameAdapter, valid_url: str, incremental: bool = True) -> None:
    """执行拉取、按游戏合并策略落盘，并询问是否展示分析报告。"""
    uid = adapter.probe_uid(valid_url)
    existing_account = load_account_data(adapter.game_id, uid) if (uid and incremental) else None

    if uid and existing_account and existing_account.records:
        print(f"检测到本地已有 UID {uid} 的历史记录，将进行增量拉取...")
    elif uid:
        print(f"识别到账号 UID: {uid}，开始全量拉取...")
    else:
        print("开始拉取各卡池抽卡记录...")

    result = adapter.fetch_records(
        valid_url=valid_url,
        existing_account=existing_account,
        incremental=incremental,
        progress_callback=print,
    )

    final_uid = result.uid or uid
    if not final_uid:
        print("\n未拉取到任何抽卡记录（该账号近期可能没有抽卡记录）。")
        return

    saved_path, total_count, added_count = merge_and_save_account(
        game_id=adapter.game_id,
        uid=final_uid,
        incoming=result.records,
        merge_fn=adapter.merge_records,
        lang=result.lang,
        timezone=result.timezone,
    )
    print(f"\n保存成功！[{adapter.display_name}] UID: {final_uid}")
    print(f"  文件路径: {saved_path}")
    print(f"  本次新增: {added_count} 条  |  本地累计: {total_count} 条")

    if adapter.capabilities.stats_analysis:
        show = input("\n是否立即查看该账号的抽卡统计报告？[Y/n] > ").strip().lower()
        if show in ("", "y", "yes"):
            account = load_account_data(adapter.game_id, final_uid)
            if account:
                adapter.render_report(account)


def _format_platform_names(platforms: tuple) -> str:
    name_map = {"win32": "Windows", "darwin": "macOS", "linux": "Linux"}
    labels = [name_map.get(p, p) for p in platforms]
    if len(labels) == 1:
        return f"仅 {labels[0]}"
    return " / ".join(labels)


def handle_auto_fetch(adapter: GameAdapter) -> None:
    if not adapter.capabilities.auto_fetch:
        print(f"\n[{adapter.display_name}] 暂不支持自动读取游戏日志或缓存。")
        return
    if sys.platform not in adapter.capabilities.auto_fetch_platforms:
        supported = _format_platform_names(adapter.capabilities.auto_fetch_platforms)
        print(f"\n[暂不支持] {adapter.display_name} 自动读取本地记录目前仅支持 {supported}。")
        print("当前系统请使用菜单 [2] 手动粘贴抽卡链接，或 [5] 导入外部记录文件。")
        return

    print(f"\n--- 自动读取{adapter.display_name}本地抽卡链接 ---")
    if adapter.auto_fetch_hint:
        print(f"提示：{adapter.auto_fetch_hint}")
    custom_dir: Optional[str] = None

    while True:
        try:
            candidates = adapter.find_urls_local(custom_dir=custom_dir)
            break
        except UrlFindError as exc:
            print(f"\n[读取失败] {exc}")
            retry = input(f"\n是否手动输入{adapter.display_name}游戏目录或日志路径重试？（直接回车返回主菜单）> ").strip()
            if not retry:
                return
            custom_dir = retry

    print(f"发现 {len(candidates)} 条候选链接，正在验证最新可用链接...")
    try:
        source, valid_url = adapter.pick_valid_url(candidates)
        print(f"验证通过！来源: {source}")
    except (AuthKeyExpiredError, FetchError) as exc:
        print(f"\n[链接验证失败] {exc}")
        return

    mode = input("拉取模式：[1] 增量拉取（推荐，直接回车）  [2] 全量拉取 > ").strip()
    incremental = mode != "2"

    try:
        _sync_with_url(adapter, valid_url, incremental=incremental)
    except (AuthKeyExpiredError, FetchError) as exc:
        print(f"\n[拉取失败] {exc}")


def handle_manual_fetch(adapter: GameAdapter) -> None:
    if not adapter.capabilities.manual_fetch:
        print(f"\n[{adapter.display_name}] 暂不支持手动粘贴链接同步。")
        return

    print(f"\n--- 手动粘贴{adapter.display_name}抽卡链接拉取 ---")
    raw = input(adapter.manual_url_hint).strip()
    if not raw:
        return
    url = adapter.normalize_url(raw)
    if not url:
        print("链接格式不正确：请检查是否粘贴了完整的抽卡记录链接。")
        return

    try:
        _sync_with_url(adapter, url, incremental=True)
    except (AuthKeyExpiredError, FetchError) as exc:
        print(f"\n[拉取失败] {exc}")


def handle_view_stats(adapter: GameAdapter) -> None:
    if not adapter.capabilities.stats_analysis:
        print(f"\n[{adapter.display_name}] 暂不支持真实抽卡记录统计分析。")
        return

    selected_uid = _select_saved_uid(adapter)
    if not selected_uid:
        return

    account = load_account_data(adapter.game_id, selected_uid)
    if not account:
        print(f"读取 UID {selected_uid} 数据失败。")
        return

    scopes = adapter.get_view_scopes()
    pool_filter = "all"
    if scopes:
        scope_text = "  ".join(f"[{key}] {label}" for key, label, _ in scopes)
        print(f"\n查看范围：[直接回车] 全部卡池  {scope_text}")
        scope_map = {key: code for key, _, code in scopes}
        scope = input("请选择 > ").strip()
        pool_filter = scope_map.get(scope, "all")

    adapter.render_report(account, pool_filter=pool_filter)


def handle_calibration(adapter: GameAdapter) -> None:
    if not adapter.capabilities.calibration:
        print(f"\n[{adapter.display_name}] 暂不支持手动校准。")
        return

    selected_uid = _select_saved_uid(adapter)
    if not selected_uid:
        return
    account = load_account_data(adapter.game_id, selected_uid)
    if not account:
        print(f"读取 UID {selected_uid} 数据失败。")
        return

    adapter.run_calibration_cli(account)


def _do_import_external(adapter: GameAdapter) -> None:
    print(f"\n--- 导入外部 {adapter.import_format_name} 文件 ---")
    if adapter.import_hint:
        print(adapter.import_hint)
    file_path = input("请输入 JSON 文件路径（可直接把文件拖入窗口，回车取消）> ").strip()
    if not file_path:
        return

    try:
        results = adapter.import_external_file(file_path)
    except Exception as exc:
        print(f"[导入失败] {exc}")
        return

    if not results:
        print(f"文件中未找到有效的{adapter.display_name}抽卡数据。")
        return

    for uid, path, total, added in results:
        print(f"导入成功！UID: {uid} | 本次新增: {added} 条 | 本地累计: {total} 条")
        print(f"  保存位置: {path}")


def _do_export_external(adapter: GameAdapter) -> None:
    selected_uid = _select_saved_uid(adapter)
    if not selected_uid:
        return

    account = load_account_data(adapter.game_id, selected_uid)
    if not account:
        print(f"读取 UID {selected_uid} 数据失败。")
        return

    default_out = DEFAULT_DATA_DIR / adapter.game_id / f"export_{selected_uid}.json"
    raw_path = input(f"请输入导出路径 [默认: {default_out}] > ").strip().strip("\"'")
    out_path = Path(raw_path) if raw_path else default_out

    try:
        saved = adapter.export_external_file(account, out_path)
        print(f"\n导出 {adapter.export_format_name} 成功！文件路径: {saved}")
    except Exception as exc:
        print(f"[导出失败] {exc}")


def handle_external_io(adapter: GameAdapter) -> None:
    caps = adapter.capabilities
    if not caps.import_external and not caps.export_external:
        print(f"\n[{adapter.display_name}] 暂不支持外部记录导入或导出。")
        return
    if caps.import_external and not caps.export_external:
        _do_import_external(adapter)
        return
    if caps.export_external and not caps.import_external:
        _do_export_external(adapter)
        return

    print(f"\n--- 外部记录导入 / 导出 [{adapter.display_name}] ---")
    print(f"  [1] 导入外部 {adapter.import_format_name} 文件合并到本地")
    print(f"  [2] 导出本地记录为 {adapter.export_format_name}")
    print("  [0] 返回主菜单")
    sub = input("请选择 [0-2] > ").strip()
    if sub == "1":
        _do_import_external(adapter)
    elif sub == "2":
        _do_export_external(adapter)
    elif sub not in ("0", ""):
        print("无效选项。")


def handle_simulator(adapter: GameAdapter) -> None:
    if not adapter.capabilities.simulator:
        print(f"\n[{adapter.display_name}] 暂不支持抽卡模拟。")
        return
    run_simulator_cli(adapter.game_id)


def _capability_tags(adapter: GameAdapter) -> str:
    caps = adapter.capabilities
    tags = []
    if caps.stats_analysis:
        tags.append("抽卡分析/同步")
    if caps.simulator:
        tags.append("抽卡模拟")
    return "、".join(tags) if tags else "暂无可用功能"


def select_startup_game() -> Optional[str]:
    """启动时展示游戏列表，以上次选择的游戏为默认项（直接回车快速进入）。"""
    adapters = list_adapters()
    if len(adapters) == 1:
        save_last_game_id(adapters[0].game_id)
        return adapters[0].game_id

    last_game_id = load_last_game_id()
    default_adapter = next(
        (a for a in adapters if a.game_id == last_game_id),
        adapters[0],
    )

    print("\n================== 抽卡记录本地助手 ==================")
    print("请选择要使用的游戏：")
    for idx, adapter in enumerate(adapters, start=1):
        default_mark = " [默认]" if adapter.game_id == default_adapter.game_id else ""
        print(f"  [{idx}] {adapter.display_name} ({adapter.game_id}){default_mark}  - {_capability_tags(adapter)}")
    print("  [0] 退出")
    print("======================================================")

    while True:
        try:
            raw = input(
                f"请选择游戏序号或 ID [直接回车默认: {default_adapter.display_name}] > "
            ).strip().lower()
        except (KeyboardInterrupt, EOFError):
            print("\n已退出。")
            return None

        if raw == "0":
            print("已退出。")
            return None
        if raw == "":
            chosen_id = default_adapter.game_id
            break
        if raw.isdigit() and 1 <= int(raw) <= len(adapters):
            chosen_id = adapters[int(raw) - 1].game_id
            break
        matched = next((a.game_id for a in adapters if a.game_id.lower() == raw), None)
        if matched is not None:
            chosen_id = matched
            break
        print("无效的游戏选择，请重新输入。")

    save_last_game_id(chosen_id)
    return chosen_id


def handle_switch_game(current_game_id: str) -> str:
    adapters = list_adapters()
    print("\n--- 切换当前游戏 ---")
    for idx, adapter in enumerate(adapters, start=1):
        cur_mark = " (当前)" if adapter.game_id == current_game_id else ""
        print(f"  [{idx}] {adapter.display_name} ({adapter.game_id}){cur_mark}  - {_capability_tags(adapter)}")

    raw = input("请选择游戏序号或 ID（直接回车保持当前）> ").strip().lower()
    if not raw:
        return current_game_id
    new_game_id: Optional[str] = None
    if raw.isdigit() and 1 <= int(raw) <= len(adapters):
        new_game_id = adapters[int(raw) - 1].game_id
    else:
        for adapter in adapters:
            if adapter.game_id.lower() == raw:
                new_game_id = adapter.game_id
                break

    if new_game_id is None:
        print("无效的游戏选择，保持当前游戏。")
        return current_game_id

    if new_game_id != current_game_id:
        save_last_game_id(new_game_id)
    return new_game_id


def _print_menu(adapter: GameAdapter) -> None:
    caps = adapter.capabilities
    print("\n================== 抽卡记录本地助手 ==================")
    print(f"  当前游戏: {adapter.display_name} ({adapter.game_id})   [输入 g 切换游戏]")
    print("------------------------------------------------------")
    if caps.auto_fetch:
        plat_desc = _format_platform_names(caps.auto_fetch_platforms)
        print(f"  [1] 自动读取本地日志/缓存并同步抽卡记录（{plat_desc}）")
    if caps.manual_fetch:
        print("  [2] 手动粘贴抽卡链接并同步")
    if caps.stats_analysis:
        print("  [3] 查看本地账号抽卡统计与欧非评级报告")
    if caps.calibration:
        print(f"  [4] 手动校准（{adapter.calibration_menu_desc}）")
    if caps.import_external and caps.export_external:
        print(f"  [5] 导入 / 导出外部记录（{adapter.import_format_name}）")
    elif caps.import_external:
        print(f"  [5] 导入外部 {adapter.import_format_name} 文件合并到本地")
    elif caps.export_external:
        print(f"  [5] 导出为外部标准格式（{adapter.export_format_name}）")
    if caps.simulator:
        print("  [6] 启动抽卡模拟器")
    print("  [g] 切换当前游戏")
    print("  [0] 退出")
    print("======================================================")


def main() -> None:
    setup_console_encoding()
    register_builtin_games()

    if not list_adapters():
        print("未注册任何游戏适配器，程序退出。")
        return

    current_game_id = select_startup_game()
    if not current_game_id:
        return

    while True:
        adapter = get_adapter(current_game_id)
        _print_menu(adapter)

        try:
            choice = input("请选择操作 > ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print("\n已退出。")
            break

        if choice == "0":
            print("已退出。")
            break
        elif choice == "g":
            current_game_id = handle_switch_game(current_game_id)
        elif choice == "1":
            handle_auto_fetch(adapter)
        elif choice == "2":
            handle_manual_fetch(adapter)
        elif choice == "3":
            handle_view_stats(adapter)
        elif choice == "4":
            handle_calibration(adapter)
        elif choice == "5":
            handle_external_io(adapter)
        elif choice == "6":
            handle_simulator(adapter)
        else:
            print("无效选项，请重新选择。")


if __name__ == "__main__":
    main()
