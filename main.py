"""抽卡记录本地同步、统计与模拟助手（跨平台命令行版）。"""

import sys
from typing import Optional

from analyzer import (
    group_records_by_pool,
    list_character_small_pity_wins,
    list_weapon_golds,
    print_account_report,
)
from calibration import (
    AccountCalibration,
    WEAPON_OUTCOME_GUARANTEED,
    WEAPON_OUTCOME_LOSS_STD,
    WEAPON_OUTCOME_LOSS_UP,
    WEAPON_OUTCOME_WIN,
    load_calibration,
    reset_calibration,
    save_calibration,
)
from fetcher import (
    AuthKeyExpiredError,
    FetchError,
    _build_api_url,
    _request_json,
    fetch_all_pools,
    pick_valid_url,
)
from simulator import run_simulator_cli
from storage import (
    DEFAULT_DATA_DIR,
    get_latest_ids_by_pool,
    import_uigf_file,
    list_saved_uids,
    load_account_data,
    merge_and_save,
)
from url_finder import UrlFindError, find_gacha_urls_windows, normalize_gacha_url


def _setup_console_encoding() -> None:
    """尽量避免 Windows 旧版控制台输出中文或进度条字符时乱码。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def _prompt_int(prompt: str, default: int, min_val: int, max_val: int) -> int:
    while True:
        raw = input(f"{prompt} [当前 {default}，直接回车保持] > ").strip()
        if raw == "":
            return default
        if raw.isdigit() and min_val <= int(raw) <= max_val:
            return int(raw)
        print(f"请输入 {min_val}~{max_val} 之间的整数。")


def _prompt_bool(prompt: str, default: bool) -> bool:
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


def _select_saved_uid() -> Optional[str]:
    uids = list_saved_uids()
    if not uids:
        print(f"\n本地暂无保存的抽卡记录（数据目录: {DEFAULT_DATA_DIR}）。")
        print("请先使用菜单 [1] 拉取记录，或使用 [5] 导入已有的 UIGF JSON 文件。")
        return None
    if len(uids) == 1:
        return uids[0]

    print("\n已保存的账号列表：")
    for idx, uid in enumerate(uids, start=1):
        print(f"  [{idx}] UID: {uid}")
    choice = input("请选择账号序号（直接回车取消）> ").strip()
    if not choice:
        return None
    if not choice.isdigit() or not (1 <= int(choice) <= len(uids)):
        print("序号无效。")
        return None
    return uids[int(choice) - 1]


def _probe_uid(valid_url: str) -> str:
    """用 1 条轻量请求快速探测当前链接对应的 UID，以便增量拉取前读取本地水位。"""
    for pool_type in ("301", "200", "302", "500", "100"):
        probe_url = _build_api_url(valid_url, gacha_type=pool_type, page=1, end_id="0", size=1)
        try:
            payload = _request_json(probe_url)
            items = (payload.get("data") or {}).get("list") or []
            if items:
                uid = str(items[0].get("uid", "")).strip()
                if uid:
                    return uid
        except FetchError:
            break
    return ""


def _sync_with_url(valid_url: str, incremental: bool = True) -> None:
    """执行拉取、本地 UIGF 合并保存，并询问是否展示分析报告。"""
    uid = _probe_uid(valid_url)
    latest_ids = get_latest_ids_by_pool(uid) if (uid and incremental) else {}

    if uid and latest_ids:
        print(f"检测到本地已有 UID {uid} 的历史记录，将进行增量拉取...")
    elif uid:
        print(f"识别到账号 UID: {uid}，开始首次全量拉取...")
    else:
        print("开始拉取各卡池抽卡记录...")

    result = fetch_all_pools(
        base_url=valid_url,
        latest_ids_by_pool=latest_ids,
        incremental=incremental,
        progress_callback=print,
    )

    final_uid = result.uid or uid
    if not final_uid:
        print("\n未拉取到任何抽卡记录（该账号近 1 年可能没有抽卡记录）。")
        return

    saved_path, total_count, added_count = merge_and_save(
        uid=final_uid,
        new_records=result.records,
        lang=result.lang,
        timezone=result.timezone,
    )
    print(f"\n保存成功！UID: {final_uid}")
    print(f"  文件路径: {saved_path}")
    print(f"  本次新增: {added_count} 条  |  本地累计: {total_count} 条")

    show = input("\n是否立即查看该账号的抽卡统计报告？[Y/n] > ").strip().lower()
    if show in ("", "y", "yes"):
        account = load_account_data(final_uid)
        if account:
            print_account_report(account, calibration=load_calibration(final_uid))


def handle_auto_fetch() -> None:
    if sys.platform != "win32":
        print("\n[暂不支持] 自动读取游戏缓存目前仅支持 Windows 端。")
        print("当前系统请使用菜单 [2] 手动粘贴抽卡链接，或 [5] 导入外部 UIGF JSON 文件。")
        return

    print("\n--- Windows 自动读取原神抽卡链接 ---")
    print("提示：请确保已在游戏内打开过一次【祈愿 -> 历史记录】。")
    custom_dir: Optional[str] = None

    while True:
        try:
            candidates = find_gacha_urls_windows(custom_data_dir=custom_dir)
            break
        except UrlFindError as exc:
            print(f"\n[读取失败] {exc}")
            retry = input("\n是否手动输入原神游戏目录重试？（直接回车返回主菜单）> ").strip()
            if not retry:
                return
            custom_dir = retry

    print(f"在缓存中发现 {len(candidates)} 条候选链接，正在验证最新可用链接...")
    try:
        source, valid_url = pick_valid_url(candidates)
        print(f"验证通过！来源: {source}")
    except (AuthKeyExpiredError, FetchError) as exc:
        print(f"\n[链接验证失败] {exc}")
        return

    mode = input("拉取模式：[1] 增量拉取（推荐，直接回车）  [2] 全量拉取 > ").strip()
    incremental = mode != "2"

    try:
        _sync_with_url(valid_url, incremental=incremental)
    except (AuthKeyExpiredError, FetchError) as exc:
        print(f"\n[拉取失败] {exc}")


def handle_manual_fetch() -> None:
    print("\n--- 手动粘贴抽卡链接拉取 ---")
    raw = input("请粘贴包含 authkey 的 getGachaLog 链接（直接回车取消）> ").strip()
    if not raw:
        return
    url = normalize_gacha_url(raw)
    if not url:
        print("链接格式不正确：请确认是包含 getGachaLog 和 authkey 参数的完整链接。")
        return

    try:
        _sync_with_url(url, incremental=True)
    except (AuthKeyExpiredError, FetchError) as exc:
        print(f"\n[拉取失败] {exc}")


def handle_view_stats() -> None:
    selected_uid = _select_saved_uid()
    if not selected_uid:
        return

    account = load_account_data(selected_uid)
    if not account:
        print(f"读取 UID {selected_uid} 数据失败。")
        return

    cal = load_calibration(selected_uid)
    print("\n查看范围：[直接回车] 全部卡池  [1] 角色池  [2] 武器池  [3] 常驻池  [4] 集录池")
    scope_map = {"": "all", "1": "301", "2": "302", "3": "200", "4": "500"}
    scope = input("请选择 > ").strip()
    pool_filter = scope_map.get(scope, "all")
    print_account_report(account, calibration=cal, pool_filter=pool_filter)


def _calibrate_character_pool(cal: AccountCalibration, records: list) -> None:
    print("\n--- 角色池校准（起点状态 + 捕获明光标记）---")
    c = cal.character
    incremental_only = False

    if c.configured:
        all_candidates = list_character_small_pity_wins(
            records, initial_pity=c.initial_pity, initial_guaranteed=c.initial_guaranteed
        )
        last_id_int = int(c.last_reviewed_id) if c.last_reviewed_id.isdigit() else 0
        pending_count = sum(1 for item in all_candidates if int(item["id"]) > last_id_int)
        print(f"检测到已有角色池校准配置（新增未确认的小保底不歪出金: {pending_count} 条）。")
        mode = input("请选择模式：[1] 仅校准新增记录（默认）  [2] 全量重新校准 > ").strip()
        incremental_only = mode != "2"

    if not incremental_only:
        print("提示：起点是指本地最早一条记录之前的状态（如果记不清，直接回车按默认值即可）。")
        c.initial_pity = _prompt_int("1. 本地首抽前已垫水位 (0-89)", c.initial_pity, 0, 89)
        c.initial_guaranteed = _prompt_bool("2. 本地首抽前是否正处于大保底？", c.initial_guaranteed)
        c.initial_radiance_counter = _prompt_int(
            "3. 本地首抽前捕获明光初始计数 (0-3，默认 1)", c.initial_radiance_counter, 0, 3
        )

    candidates = list_character_small_pity_wins(
        records, initial_pity=c.initial_pity, initial_guaranteed=c.initial_guaranteed
    )
    existing_rad = set(c.radiance_ids)

    if incremental_only:
        last_id_int = int(c.last_reviewed_id) if c.last_reviewed_id.isdigit() else 0
        to_review = [item for item in candidates if int(item["id"]) > last_id_int]
        if not to_review:
            print("\n暂无新增需要校准的“小保底不歪”出金记录。")
            return
        print(f"\n共检测到 {len(to_review)} 条新增“小保底不歪”出金（旧记录与大保底/歪常驻已自动跳过）。")
        print("请确认每次是否触发了【捕获明光】（输入 s 可跳过剩余条目）：")
        new_rad_ids = list(c.radiance_ids)
        reviewed_up_to = c.last_reviewed_id
        for idx, item in enumerate(to_review, start=1):
            rec_id = item["id"]
            raw = input(
                f"  ({idx}/{len(to_review)}) {item['date']} | {item['name']} ({item['pity_used']}抽) "
                "是否触发捕获明光？[y/N/s] > "
            ).strip().lower()
            if raw == "s":
                break
            if raw in ("y", "yes", "1", "是") and rec_id not in existing_rad:
                new_rad_ids.append(rec_id)
            reviewed_up_to = rec_id
        c.radiance_ids = new_rad_ids
        if reviewed_up_to:
            c.last_reviewed_id = reviewed_up_to
    else:
        if candidates:
            print(f"\n共筛选出 {len(candidates)} 次“小保底不歪”出金（大保底与歪常驻已自动跳过）。")
            print("请确认每次是否触发了【捕获明光】（输入 s 可跳过剩余条目）：")
            new_rad_ids = []
            reviewed_up_to = ""
            for idx, item in enumerate(candidates, start=1):
                rec_id = item["id"]
                cur_flag = rec_id in existing_rad
                hint = "Y/n" if cur_flag else "y/N"
                raw = input(
                    f"  ({idx}/{len(candidates)}) {item['date']} | {item['name']} ({item['pity_used']}抽) "
                    f"是否触发捕获明光？[{hint}/s] > "
                ).strip().lower()
                if raw == "s":
                    for rest in candidates[idx - 1 :]:
                        if rest["id"] in existing_rad:
                            new_rad_ids.append(rest["id"])
                    break
                if raw == "":
                    if cur_flag:
                        new_rad_ids.append(rec_id)
                elif raw in ("y", "yes", "1", "是"):
                    new_rad_ids.append(rec_id)
                reviewed_up_to = rec_id
            c.radiance_ids = new_rad_ids
            if reviewed_up_to:
                c.last_reviewed_id = reviewed_up_to
        else:
            print("\n当前角色池记录中暂无“小保底不歪”出金，无需标记捕获明光。")

    c.configured = True
    path = save_calibration(cal)
    print(f"\n角色池校准已保存！({path})")


def _calibrate_weapon_pool(cal: AccountCalibration, records: list) -> None:
    print("\n--- 武器池校准（起点状态 + 单金定轨结果）---")
    print("提示：完成校准后，武器池将自动解锁平均每把定轨抽数、定轨不歪率与综合欧非评级。")
    w = cal.weapon
    incremental_only = False

    if w.configured:
        existing_golds = list_weapon_golds(records, initial_pity=w.initial_pity)
        pending_count = sum(1 for item in existing_golds if item["id"] not in w.gold_outcomes)
        print(f"检测到已有武器池校准配置（新增未校准的武器出金: {pending_count} 条）。")
        mode = input("请选择模式：[1] 仅校准新增记录（默认）  [2] 全量重新校准 > ").strip()
        incremental_only = mode != "2"

    if not incremental_only:
        w.initial_pity = _prompt_int("1. 本地首抽前已垫水位 (0-79)", w.initial_pity, 0, 79)
        w.initial_guaranteed = _prompt_bool("2. 本地首抽前是否已满命定值 (1/1)？", w.initial_guaranteed)

    golds = list_weapon_golds(records, initial_pity=w.initial_pity)
    outcomes = dict(w.gold_outcomes) if incremental_only else {}
    old_outcomes = dict(w.gold_outcomes)

    if golds:
        if incremental_only and all(item["id"] in outcomes for item in golds):
            print("\n暂无新增需要校准的武器出金记录。")
            return

        if incremental_only:
            pending_total = sum(1 for item in golds if item["id"] not in outcomes)
            print(f"\n共检测到 {pending_total} 条新增武器出金（已校准的历史记录已自动继承并推演命定值）：")
        else:
            print(f"\n共检测到 {len(golds)} 次武器池出金，按时间顺序逐条确认：")

        guaranteed = w.initial_guaranteed
        shown_idx = 0
        total_to_show = sum(1 for item in golds if (not incremental_only or item["id"] not in outcomes))

        for item in golds:
            rec_id = item["id"]
            # 增量模式下，已校准过的记录直接沿用并推进 guaranteed 状态
            if incremental_only and rec_id in outcomes:
                saved = outcomes[rec_id]
                if saved in (WEAPON_OUTCOME_LOSS_UP, WEAPON_OUTCOME_LOSS_STD):
                    guaranteed = True
                elif saved in (WEAPON_OUTCOME_GUARANTEED, WEAPON_OUTCOME_WIN):
                    guaranteed = False
                continue

            shown_idx += 1
            if guaranteed:
                print(
                    f"  ({shown_idx}/{total_to_show}) {item['date']} | {item['name']} ({item['pity_used']}抽) "
                    "-> 当前命定值 1/1，自动判定为【满定轨必出】"
                )
                outcomes[rec_id] = WEAPON_OUTCOME_GUARANTEED
                guaranteed = False
                continue

            if item["is_standard"]:
                print(
                    f"  ({shown_idx}/{total_to_show}) {item['date']} | {item['name']} ({item['pity_used']}抽) "
                    "-> 常驻五星，自动判定为【歪常驻（命定值 -> 1/1）】"
                )
                outcomes[rec_id] = WEAPON_OUTCOME_LOSS_STD
                guaranteed = True
                continue

            prev = old_outcomes.get(rec_id)
            default_choice = "2" if prev == WEAPON_OUTCOME_LOSS_UP else "1"
            while True:
                raw = input(
                    f"  ({shown_idx}/{total_to_show}) {item['date']} | {item['name']} ({item['pity_used']}抽)\n"
                    f"      [1] 直出定轨（不歪）  [2] 歪了另一把UP（命定值->1/1）  [默认 {default_choice}] > "
                ).strip()
                choice = raw or default_choice
                if choice == "1":
                    outcomes[rec_id] = WEAPON_OUTCOME_WIN
                    break
                if choice == "2":
                    outcomes[rec_id] = WEAPON_OUTCOME_LOSS_UP
                    guaranteed = True
                    break
                print("      请输入 1 或 2。")
        w.gold_outcomes = outcomes
    else:
        print("\n当前武器池暂无五星出金记录。")

    w.configured = True
    path = save_calibration(cal)
    print(f"\n武器池校准已保存！({path})")


def _calibrate_standard_pool(cal: AccountCalibration) -> None:
    print("\n--- 常驻池校准（起点水位）---")
    s = cal.standard
    s.initial_pity = _prompt_int("本地首抽前常驻池已垫水位 (0-89)", s.initial_pity, 0, 89)
    s.configured = True
    path = save_calibration(cal)
    print(f"\n常驻池校准已保存！({path})")


def handle_calibration() -> None:
    selected_uid = _select_saved_uid()
    if not selected_uid:
        return
    account = load_account_data(selected_uid)
    if not account:
        print(f"读取 UID {selected_uid} 数据失败。")
        return

    grouped = group_records_by_pool(account.get("list", []))
    cal = load_calibration(selected_uid)

    while True:
        print(f"\n--- 账号 UID {selected_uid} 校准菜单 ---")
        print(f"  [1] 校准角色池（起点水位/大保底/捕获明光）  [{'已校准' if cal.character.configured else '未校准'}]")
        print(f"  [2] 校准武器池（起点水位/定轨结果）        [{'已校准' if cal.weapon.configured else '未校准'}]")
        print(f"  [3] 校准常驻池（起点水位）                 [{'已校准' if cal.standard.configured else '未校准'}]")
        print("  [4] 查看校准后的最新统计报告")
        print("  [5] 重置并清除该账号的所有校准数据")
        print("  [0] 返回主菜单")

        sub = input("请选择 [0-5] > ").strip()
        if sub == "0" or sub == "":
            break
        elif sub == "1":
            _calibrate_character_pool(cal, grouped.get("301", []))
        elif sub == "2":
            _calibrate_weapon_pool(cal, grouped.get("302", []))
        elif sub == "3":
            _calibrate_standard_pool(cal)
        elif sub == "4":
            print_account_report(account, calibration=cal)
        elif sub == "5":
            if _prompt_bool("确认清除该账号的所有校准配置？", False):
                reset_calibration(selected_uid)
                cal = load_calibration(selected_uid)
                print("已清除校准配置（原始 UIGF 抽卡数据不受影响）。")
        else:
            print("无效选项，请输入 0-5。")


def handle_import_uigf() -> None:
    print("\n--- 导入外部 UIGF JSON 文件 ---")
    print("支持提瓦特小助手、胡桃工具箱、寻空等工具导出的 UIGF v2/v3/v4 JSON 文件。")
    file_path = input("请输入 JSON 文件路径（可直接把文件拖入窗口，回车取消）> ").strip()
    if not file_path:
        return

    try:
        results = import_uigf_file(file_path)
    except Exception as exc:
        print(f"[导入失败] {exc}")
        return

    if not results:
        print("文件中未找到有效的原神抽卡数据。")
        return

    for uid, path, total, added in results:
        print(f"导入成功！UID: {uid} | 本次新增: {added} 条 | 本地累计: {total} 条")
        print(f"  保存位置: {path}")


def main() -> None:
    _setup_console_encoding()

    while True:
        print("\n================== 抽卡记录本地助手 ==================")
        print("  [1] 自动读取游戏缓存并同步抽卡记录（仅 Windows）")
        print("  [2] 手动粘贴抽卡链接并同步")
        print("  [3] 查看本地账号抽卡统计与欧非评级报告")
        print("  [4] 手动校准（捕获明光 / 武器定轨 / 起点水位）")
        print("  [5] 导入外部 UIGF JSON 文件合并到本地")
        print("  [6] 启动抽卡模拟器（支持原神/蓝原）")
        print("  [0] 退出")
        print("======================================================")

        try:
            choice = input("请选择操作 [0-6] > ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n已退出。")
            break

        if choice == "0":
            print("已退出。")
            break
        elif choice == "1":
            handle_auto_fetch()
        elif choice == "2":
            handle_manual_fetch()
        elif choice == "3":
            handle_view_stats()
        elif choice == "4":
            handle_calibration()
        elif choice == "5":
            handle_import_uigf()
        elif choice == "6":
            run_simulator_cli()
        else:
            print("无效选项，请输入 0-6。")


if __name__ == "__main__":
    main()
