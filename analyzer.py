"""真实抽卡记录分析器：复用 models 与 GachaStatsEngine，支持校准与全卡池统计。"""

from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from calibration import (
    AccountCalibration,
    CharacterCalibration,
    StandardCalibration,
    WEAPON_OUTCOME_GUARANTEED,
    WEAPON_OUTCOME_LOSS_STD,
    WEAPON_OUTCOME_LOSS_UP,
    WEAPON_OUTCOME_WIN,
    WeaponCalibration,
)
from models import Game, GoldRecord, Pool, PoolState, get_pool_config
from stats_engine import GachaStatsEngine


# 原神常驻五星角色（含简中与英文名，以及规范中文名映射便于图鉴去重）
STANDARD_CHAR_CANONICAL: Dict[str, str] = {
    "琴": "琴", "Jean": "琴",
    "迪卢克": "迪卢克", "Diluc": "迪卢克",
    "七七": "七七", "Qiqi": "七七",
    "莫娜": "莫娜", "Mona": "莫娜",
    "刻晴": "刻晴", "Keqing": "刻晴",
    "提纳里": "提纳里", "Tighnari": "提纳里",
    "迪希雅": "迪希雅", "Dehya": "迪希雅",
    "梦见月瑞希": "梦见月瑞希", "Yumemizuki Mizuki": "梦见月瑞希",
}
STANDARD_CHAR_TOTAL = len(set(STANDARD_CHAR_CANONICAL.values()))

# 常驻五星角色曾经作为当期 UP 的历史时间窗（在这些时间段内抽出不算歪）
STANDARD_CHAR_UP_WINDOWS: Dict[str, Tuple[str, str]] = {
    "刻晴": ("2021-02-17 18:00:00", "2021-03-02 15:59:59"),
    "提纳里": ("2022-08-24 06:00:00", "2022-09-09 17:59:59"),
    "迪希雅": ("2023-03-01 06:00:00", "2023-03-21 17:59:59"),
    "梦见月瑞希": ("2025-02-12 06:00:00", "2025-03-04 17:59:59"),
}

# 原神常驻五星武器（共 10 把）
STANDARD_WEAPON_CANONICAL: Dict[str, str] = {
    "阿莫斯之弓": "阿莫斯之弓", "Amos' Bow": "阿莫斯之弓",
    "天空之翼": "天空之翼", "Skyward Harp": "天空之翼",
    "四风原典": "四风原典", "Lost Prayer to the Sacred Winds": "四风原典",
    "天空之卷": "天空之卷", "Skyward Atlas": "天空之卷",
    "和璞鸢": "和璞鸢", "Primordial Jade Winged-Spear": "和璞鸢",
    "天空之脊": "天空之脊", "Skyward Spine": "天空之脊",
    "狼的末路": "狼的末路", "Wolf's Gravestone": "狼的末路",
    "天空之傲": "天空之傲", "Skyward Pride": "天空之傲",
    "风鹰剑": "风鹰剑", "Aquila Favonia": "风鹰剑",
    "天空之刃": "天空之刃", "Skyward Blade": "天空之刃",
}
STANDARD_WEAPON_TOTAL = len(set(STANDARD_WEAPON_CANONICAL.values()))

POOL_DISPLAY_NAMES: Dict[str, str] = {
    "301": "角色活动祈愿",
    "302": "武器活动祈愿",
    "200": "常驻祈愿",
    "500": "集录祈愿",
    "100": "新手祈愿",
}

_CHAR_ITEM_TYPES: Set[str] = {"角色", "Character"}


def _is_character_item(rec: Dict[str, str]) -> bool:
    item_type = str(rec.get("item_type", "")).strip()
    if item_type:
        return item_type in _CHAR_ITEM_TYPES
    return rec.get("name", "") in STANDARD_CHAR_CANONICAL


def _is_standard_character_loss(name: str, pull_time: str) -> bool:
    """判断角色活动池抽出的五星是否属于“歪常驻”。"""
    canonical = STANDARD_CHAR_CANONICAL.get(name)
    if not canonical:
        return False
    window = STANDARD_CHAR_UP_WINDOWS.get(canonical)
    if window and pull_time:
        start_ts, end_ts = window
        if start_ts <= pull_time <= end_ts:
            return False
    return True


def _short_date(pull_time: str) -> str:
    return pull_time[:10] if len(pull_time) >= 10 else pull_time


def group_records_by_pool(records: List[Dict[str, str]]) -> Dict[str, List[Dict[str, str]]]:
    """按 uigf_gacha_type 分组，并保证组内按 id 升序（从最早到最新）。"""
    grouped: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for rec in records:
        pool_type = str(rec.get("uigf_gacha_type") or rec.get("gacha_type") or "")
        if pool_type == "400":
            pool_type = "301"
        if pool_type:
            grouped[pool_type].append(rec)

    for pool_type in grouped:
        grouped[pool_type].sort(key=lambda r: int(r["id"]))
    return grouped


def list_character_small_pity_wins(
    records: List[Dict[str, str]],
    initial_pity: int = 0,
    initial_guaranteed: bool = False,
) -> List[Dict[str, Any]]:
    """列出角色池中所有“小保底不歪”的五星出金（仅这些记录可能触发捕获明光，供校准向导使用）。"""
    pity = initial_pity
    guaranteed = initial_guaranteed
    candidates: List[Dict[str, Any]] = []

    for rec in records:
        pity += 1
        if str(rec.get("rank_type", "")) != "5":
            continue
        name = rec.get("name", "未知五星")
        pull_time = rec.get("time", "")
        if guaranteed:
            guaranteed = False
        elif _is_standard_character_loss(name, pull_time):
            guaranteed = True
        else:
            candidates.append(
                {
                    "id": str(rec.get("id", "")),
                    "name": name,
                    "date": _short_date(pull_time),
                    "pity_used": pity,
                }
            )
        pity = 0
    return candidates


def list_weapon_golds(records: List[Dict[str, str]], initial_pity: int = 0) -> List[Dict[str, Any]]:
    """按时间顺序列出武器池所有五星出金（供定轨校准向导使用）。"""
    pity = initial_pity
    golds: List[Dict[str, Any]] = []
    for rec in records:
        pity += 1
        if str(rec.get("rank_type", "")) != "5":
            continue
        name = rec.get("name", "未知五星")
        golds.append(
            {
                "id": str(rec.get("id", "")),
                "name": name,
                "date": _short_date(rec.get("time", "")),
                "pity_used": pity,
                "is_standard": name in STANDARD_WEAPON_CANONICAL,
            }
        )
        pity = 0
    return golds


def _build_character_pool_state(
    records: List[Dict[str, str]],
    cal: Optional[CharacterCalibration] = None,
) -> PoolState:
    """将角色活动池真实记录（结合可选校准配置）转换为 PoolState。"""
    cal = cal or CharacterCalibration()
    radiance_id_set = set(cal.radiance_ids)

    state = PoolState(
        pity=cal.initial_pity,
        total_pulls=cal.initial_pity,
        guaranteed=cal.initial_guaranteed,
        radiance_counter=cal.initial_radiance_counter,
    )

    for rec in records:
        state.pity += 1
        state.total_pulls += 1
        if str(rec.get("rank_type", "")) != "5":
            continue

        rec_id = str(rec.get("id", ""))
        name = rec.get("name", "未知五星")
        pull_time = rec.get("time", "")
        date_tag = _short_date(pull_time)

        if state.guaranteed:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=True,
                was_small_pity=False,
                radiance=False,
                label=f"{name} [不歪·大保底] ({date_tag})",
            )
            state.guaranteed = False
        elif _is_standard_character_loss(name, pull_time):
            record = GoldRecord(
                pity_used=state.pity,
                is_up=False,
                was_small_pity=True,
                radiance=False,
                label=f"{name} [歪·常驻] ({date_tag})",
            )
            state.guaranteed = True
            state.radiance_counter = min(3, state.radiance_counter + 1)
        else:
            prev_counter = state.radiance_counter
            is_radiance = (rec_id in radiance_id_set) or (cal.configured and prev_counter >= 3)
            if is_radiance:
                record = GoldRecord(
                    pity_used=state.pity,
                    is_up=True,
                    was_small_pity=True,
                    radiance=True,
                    label=f"{name} [不歪 ✨捕获明光] ({date_tag})",
                )
                state.radiance_counter = 0 if prev_counter == 0 else 1
            else:
                record = GoldRecord(
                    pity_used=state.pity,
                    is_up=True,
                    was_small_pity=True,
                    radiance=False,
                    label=f"{name} [不歪·小保底] ({date_tag})",
                )
                state.radiance_counter = max(0, prev_counter - 1)

        state.history.append(record)
        state.pity = 0

    return state


def _build_weapon_pool_state(
    records: List[Dict[str, str]],
    cal: WeaponCalibration,
) -> Tuple[PoolState, bool]:
    """结合武器池定轨校准配置构建 PoolState，返回 (state, 是否所有出金均已完成定轨归属)。"""
    state = PoolState(
        pity=cal.initial_pity,
        total_pulls=cal.initial_pity,
        guaranteed=cal.initial_guaranteed,
    )
    all_resolved = True

    for rec in records:
        state.pity += 1
        state.total_pulls += 1
        if str(rec.get("rank_type", "")) != "5":
            continue

        rec_id = str(rec.get("id", ""))
        name = rec.get("name", "未知五星")
        date_tag = _short_date(rec.get("time", ""))
        is_std = name in STANDARD_WEAPON_CANONICAL
        outcome = cal.gold_outcomes.get(rec_id)

        if state.guaranteed:
            # 命定值已满 1/1，必出定轨
            record = GoldRecord(
                pity_used=state.pity,
                is_up=True,
                was_small_pity=False,
                label=f"{name} [不歪·满定轨] ({date_tag})",
            )
            state.guaranteed = False
        elif outcome == WEAPON_OUTCOME_WIN:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=True,
                was_small_pity=True,
                label=f"{name} [不歪·直出定轨] ({date_tag})",
            )
        elif outcome == WEAPON_OUTCOME_LOSS_UP:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=False,
                was_small_pity=True,
                label=f"{name} [歪·另一把UP] ({date_tag})",
            )
            state.guaranteed = True
        elif outcome == WEAPON_OUTCOME_LOSS_STD or (outcome is None and is_std):
            # 常驻武器不可能成为定轨目标，自动归类为歪常驻
            record = GoldRecord(
                pity_used=state.pity,
                is_up=False,
                was_small_pity=True,
                label=f"{name} [歪·常驻武器] ({date_tag})",
            )
            state.guaranteed = True
        elif outcome == WEAPON_OUTCOME_GUARANTEED:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=True,
                was_small_pity=False,
                label=f"{name} [不歪·满定轨] ({date_tag})",
            )
            state.guaranteed = False
        else:
            all_resolved = False
            record = GoldRecord(
                pity_used=state.pity,
                is_up=True,
                was_small_pity=True,
                label=f"{name} [限定·未校准] ({date_tag})",
            )

        state.history.append(record)
        state.pity = 0

    return state, all_resolved


def _print_weapon_or_chronicled_report(
    engine: GachaStatsEngine,
    title: str,
    records: List[Dict[str, str]],
    pool_enum: Pool,
    initial_pity: int = 0,
    mark_standard_weapon: bool = False,
) -> None:
    """输出未校准武器池 / 集录池报告（按单金概率精确评级）。"""
    config = get_pool_config(Game.GENSHIN, pool_enum)
    expected_gold = engine.get_expected_pulls(config)
    total = len(records) + initial_pity

    print(f"\n================ [{title}] 抽卡统计报告 ================")
    if total == 0:
        print("  该卡池暂无抽卡记录。")
        print("========================================================\n")
        return

    pity = initial_pity
    golds: List[Tuple[int, str]] = []
    for rec in records:
        pity += 1
        if str(rec.get("rank_type", "")) == "5":
            name = rec.get("name", "未知五星")
            date_tag = _short_date(rec.get("time", ""))
            tag = ""
            if mark_standard_weapon:
                tag = " [常驻]" if name in STANDARD_WEAPON_CANONICAL else " [限定]"
            golds.append((pity, f"{name}{tag} ({date_tag})"))
            pity = 0

    gold_count = len(golds)
    print(f"  总抽数: {total} 抽   |   当前已垫水位: {pity} / {config.hard_pity} 抽")
    if mark_standard_weapon:
        print("  说明: 尚未完成武器定轨校准，当前按单金抽数评级（可在主菜单 [4] 校准以解锁综合评级）。")
    print("--------------------------------------------------------")

    if gold_count == 0:
        print("  总出金数: 0 金")
        print("  运气评级: 暂未出金，继续加油！")
        print("========================================================\n")
        return

    cost_for_golds = total - pity
    avg_gold = cost_for_golds / gold_count
    gold_rate = (gold_count / total) * 100
    min_pity = min(g[0] for g in golds)
    max_pity = max(g[0] for g in golds)
    beat_pct = engine.calc_gold_beat_pct(config, gold_count, cost_for_golds)

    print(f"  总出金数: {gold_count} 金 (综合出金率/含垫抽: {gold_rate:.2f}%)")
    print(f"  平均每金: {avg_gold:.1f} 抽 (理论期望: {expected_gold:.1f} 抽)")
    print(f"  最欧一金: {min_pity} 抽   |   最非一金: {max_pity} 抽")
    print(f"  单金评级: {engine.evaluate_luck(beat_pct)}")
    print("--------------------------------------------------------")
    print("  出金历史记录:")
    for idx, (p, label) in enumerate(golds, start=1):
        bar = engine.format_pity_bar(p, config.hard_pity)
        print(f"   第 {idx:>2} 金 | {p:>2} 抽 [{bar}] {label}")
    print("========================================================\n")


def print_standard_pool_report(
    engine: GachaStatsEngine,
    records: List[Dict[str, str]],
    cal: Optional[StandardCalibration] = None,
) -> None:
    """常驻池（200）专属统计报告：单金欧非评级 + 角色/武器分布 + 图鉴进度 + 四星简报。"""
    cal = cal or StandardCalibration()
    config = get_pool_config(Game.GENSHIN, Pool.STANDARD)
    expected_gold = engine.get_expected_pulls(config)
    total = len(records) + cal.initial_pity
    cal_tag = " [已校准]" if cal.configured else ""

    print(f"\n================ [原神 - 常驻祈愿 (200){cal_tag}] 专属统计报告 ================")
    if total == 0:
        print("  常驻池暂无抽卡记录。")
        print("======================================================================\n")
        return

    pity = cal.initial_pity
    golds: List[Tuple[int, str, bool, str]] = []
    four_star_chars = 0
    four_star_weapons = 0

    for rec in records:
        pity += 1
        rank = str(rec.get("rank_type", ""))
        is_char = _is_character_item(rec)
        if rank == "4":
            if is_char:
                four_star_chars += 1
            else:
                four_star_weapons += 1
        elif rank == "5":
            name = rec.get("name", "未知五星")
            date_tag = _short_date(rec.get("time", ""))
            golds.append((pity, name, is_char, date_tag))
            pity = 0

    gold_count = len(golds)
    four_total = four_star_chars + four_star_weapons
    four_rate = (four_total / len(records)) * 100 if records else 0.0

    print(f"  总抽数: {total} 抽   |   当前已垫水位: {pity} / {config.hard_pity} 抽")
    print(
        f"  四星统计: 共 {four_total} 个 (出率 {four_rate:.2f}%) | "
        f"角色 {four_star_chars} 个 / 武器 {four_star_weapons} 把"
    )
    print("----------------------------------------------------------------------")

    if gold_count == 0:
        print("  总出金数: 0 金")
        print("  单金评级: 暂未出金，继续加油！")
        print("======================================================================\n")
        return

    cost_for_golds = total - pity
    avg_gold = cost_for_golds / gold_count
    gold_rate = (gold_count / total) * 100
    min_pity = min(g[0] for g in golds)
    max_pity = max(g[0] for g in golds)
    beat_pct = engine.calc_gold_beat_pct(config, gold_count, cost_for_golds)

    char_counter: Counter = Counter()
    weapon_counter: Counter = Counter()
    for _, name, is_char, _ in golds:
        if is_char:
            char_counter[STANDARD_CHAR_CANONICAL.get(name, name)] += 1
        else:
            weapon_counter[STANDARD_WEAPON_CANONICAL.get(name, name)] += 1

    char_total = sum(char_counter.values())
    weapon_total = sum(weapon_counter.values())
    char_pct = (char_total / gold_count) * 100
    weapon_pct = (weapon_total / gold_count) * 100

    collected_chars = sum(1 for k in char_counter if k in STANDARD_CHAR_CANONICAL.values())
    collected_weapons = sum(1 for k in weapon_counter if k in STANDARD_WEAPON_CANONICAL.values())

    print(f"  总出金数: {gold_count} 金 (综合出金率/含垫抽: {gold_rate:.2f}%)")
    print(f"  平均每金: {avg_gold:.1f} 抽 (理论期望: {expected_gold:.1f} 抽)")
    print(f"  最欧一金: {min_pity} 抽   |   最非一金: {max_pity} 抽")
    print(f"  单金评级: {engine.evaluate_luck(beat_pct)}")
    print("----------------------------------------------------------------------")
    print(
        f"  五星类型分布: 角色 {char_total} 个 ({char_pct:.1f}%)  |  "
        f"武器 {weapon_total} 把 ({weapon_pct:.1f}%)  [理论各约 50%]"
    )
    print(
        f"  常驻图鉴进度: 角色 {collected_chars}/{STANDARD_CHAR_TOTAL} 位  |  "
        f"武器 {collected_weapons}/{STANDARD_WEAPON_TOTAL} 把"
    )

    if char_counter:
        char_summary = "、".join(f"{name}×{cnt}" for name, cnt in char_counter.most_common())
        print(f"  已出五星角色: {char_summary}")
    if weapon_counter:
        weapon_summary = "、".join(f"{name}×{cnt}" for name, cnt in weapon_counter.most_common())
        print(f"  已出五星武器: {weapon_summary}")

    print("----------------------------------------------------------------------")
    print("  出金历史记录:")
    for idx, (p, name, is_char, date_tag) in enumerate(golds, start=1):
        bar = engine.format_pity_bar(p, config.hard_pity)
        kind_tag = "[角色]" if is_char else "[武器]"
        print(f"   第 {idx:>2} 金 | {p:>2} 抽 [{bar}] {kind_tag} {name} ({date_tag})")
    print("======================================================================\n")


def print_account_report(
    account: Dict[str, Any],
    calibration: Optional[AccountCalibration] = None,
    pool_filter: str = "all",
) -> None:
    """打印指定账号的全量或单池抽卡分析报告（自动应用本地校准配置）。"""
    uid = str(account.get("uid", "未知"))
    cal = calibration or AccountCalibration(uid=uid)
    records: List[Dict[str, str]] = account.get("list", [])
    grouped = group_records_by_pool(records)

    total_all = len(records)
    primogems = total_all * 160
    time_range = "暂无"
    if records:
        sorted_all = sorted(records, key=lambda r: int(r["id"]))
        time_range = f"{_short_date(sorted_all[0].get('time', ''))} ~ {_short_date(sorted_all[-1].get('time', ''))}"

    cal_flags = []
    if cal.character.configured:
        cal_flags.append("角色池")
    if cal.weapon.configured:
        cal_flags.append("武器池")
    if cal.standard.configured:
        cal_flags.append("常驻池")
    cal_summary = "、".join(cal_flags) if cal_flags else "未校准（可在主菜单 [4] 设置）"

    print("\n" + "=" * 62)
    print(f"  原神账号抽卡总览  |  UID: {uid}")
    print(f"  记录时间跨度: {time_range}")
    print(f"  本地记录抽数: {total_all} 抽  (约合 {primogems:,} 原石)")
    print(f"  已启用校准项: {cal_summary}")
    print("-" * 62)

    init_pity_map = {
        "301": cal.character.initial_pity,
        "302": cal.weapon.initial_pity,
        "200": cal.standard.initial_pity,
    }
    for pool_code in ("301", "302", "200", "500", "100"):
        pool_recs = grouped.get(pool_code, [])
        if not pool_recs and pool_code in ("500", "100"):
            continue
        five_stars = sum(1 for r in pool_recs if str(r.get("rank_type", "")) == "5")
        pity = 0
        for r in reversed(pool_recs):
            if str(r.get("rank_type", "")) == "5":
                break
            pity += 1
        if five_stars == 0:
            pity += init_pity_map.get(pool_code, 0)
        print(
            f"  {POOL_DISPLAY_NAMES[pool_code]:<8} | 共 {len(pool_recs):>4} 抽 | "
            f"出金 {five_stars:>3} 个 | 当前已垫 {pity:>2} 抽"
        )
    print("=" * 62)

    engine = GachaStatsEngine()

    # 1. 角色活动祈愿（301 + 400）
    if pool_filter in ("all", "301") and (grouped.get("301") or cal.character.initial_pity > 0):
        char_cfg = get_pool_config(Game.GENSHIN, Pool.CHARACTER)
        char_state = _build_character_pool_state(grouped.get("301", []), cal.character)
        title = "原神 - 角色活动祈愿 (301/400)" + (" [已校准]" if cal.character.configured else "")
        engine.render_pool_stats(
            char_cfg,
            char_state,
            title=title,
            show_radiance_status=cal.character.configured,
        )

    # 2. 武器活动祈愿（302）
    if pool_filter in ("all", "302") and (grouped.get("302") or cal.weapon.initial_pity > 0):
        weapon_recs = grouped.get("302", [])
        if cal.weapon.configured:
            weapon_cfg = get_pool_config(Game.GENSHIN, Pool.WEAPON)
            weapon_state, all_resolved = _build_weapon_pool_state(weapon_recs, cal.weapon)
            if all_resolved:
                engine.render_pool_stats(
                    weapon_cfg,
                    weapon_state,
                    title="原神 - 武器活动祈愿 (302) [已校准定轨]",
                )
            else:
                _print_weapon_or_chronicled_report(
                    engine,
                    title="原神 - 武器活动祈愿 (302) [部分未校准]",
                    records=weapon_recs,
                    pool_enum=Pool.WEAPON,
                    initial_pity=cal.weapon.initial_pity,
                    mark_standard_weapon=True,
                )
        else:
            _print_weapon_or_chronicled_report(
                engine,
                title="原神 - 武器活动祈愿 (302)",
                records=weapon_recs,
                pool_enum=Pool.WEAPON,
                initial_pity=cal.weapon.initial_pity,
                mark_standard_weapon=True,
            )

    # 3. 常驻祈愿（200）：专属统计报告
    if pool_filter in ("all", "200") and (
        grouped.get("200") or pool_filter == "200" or cal.standard.initial_pity > 0
    ):
        print_standard_pool_report(engine, grouped.get("200", []), cal.standard)

    # 4. 集录祈愿（500）
    if pool_filter in ("all", "500") and grouped.get("500"):
        _print_weapon_or_chronicled_report(
            engine,
            title="原神 - 集录祈愿 (500)",
            records=grouped["500"],
            pool_enum=Pool.CHRONICLED,
        )
