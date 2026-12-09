"""鸣潮抽卡记录分析器：复用 GachaStatsEngine，支持本地校准与全卡池统计。"""

from collections import Counter, defaultdict
from typing import Dict, List, Optional, Set, Tuple

from core.models import AccountData, GachaRecord, GoldRecord, Pool, PoolState
from core.stats_engine import GachaStatsEngine
from games.wuwa.calibration import (
    AccountCalibration,
    CharacterCalibration,
    SimplePityCalibration,
)
from games.wuwa.config import (
    ALL_GACHA_POOLS,
    COST_PER_PULL,
    CURRENCY_NAME,
    FIFTY_FIFTY_CHAR_POOL_TYPES,
    GUARANTEED_WEAPON_POOL_TYPES,
    POOL_DISPLAY_NAMES,
    POOL_NAME_TO_TYPE,
    STANDARD_CHAR_CANONICAL,
    STANDARD_CHAR_TOTAL,
    STANDARD_WEAPON_CANONICAL,
    STANDARD_WEAPON_TOTAL,
    WUWA_POOL_CONFIG_MAP,
)


_CHAR_ITEM_TYPES: Set[str] = {"角色", "共鸣者", "Resonator", "Character"}


def _is_character_item(rec: GachaRecord) -> bool:
    item_type = rec.item_type.strip()
    if item_type:
        return item_type in _CHAR_ITEM_TYPES
    return rec.name in STANDARD_CHAR_CANONICAL


def _short_date(pull_time: str) -> str:
    return pull_time[:10] if len(pull_time) >= 10 else pull_time


def _normalize_pool_type(rec: GachaRecord) -> str:
    pool_type = (rec.pool_type or "").strip()
    if pool_type in POOL_DISPLAY_NAMES:
        return pool_type
    if pool_type in POOL_NAME_TO_TYPE:
        return POOL_NAME_TO_TYPE[pool_type]
    raw = (rec.raw_pool_type or "").strip()
    if raw in POOL_DISPLAY_NAMES:
        return raw
    if raw in POOL_NAME_TO_TYPE:
        return POOL_NAME_TO_TYPE[raw]
    return pool_type or raw


def group_records_by_pool(records: List[GachaRecord]) -> Dict[str, List[GachaRecord]]:
    """按 cardPoolType 分组，严格保留组内时间升序（由 merge_records_by_overlap 保证）。"""
    grouped: Dict[str, List[GachaRecord]] = defaultdict(list)
    for rec in records:
        pool_type = _normalize_pool_type(rec)
        if pool_type:
            grouped[pool_type].append(rec)
    return grouped


def build_character_pool_state(
    records: List[GachaRecord],
    cal: Optional[CharacterCalibration] = None,
) -> PoolState:
    """将鸣潮 50/50 角色限定池记录（结合可选校准）转换为 PoolState。"""
    cal = cal or CharacterCalibration()
    state = PoolState(
        pity=cal.initial_pity,
        total_pulls=cal.initial_pity,
        guaranteed=cal.initial_guaranteed,
    )

    for rec in records:
        state.pity += 1
        state.total_pulls += 1
        if rec.rank_type != "5":
            continue

        name = rec.name or "未知五星"
        date_tag = _short_date(rec.time)

        if state.guaranteed:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=True,
                was_small_pity=False,
                label=f"{name} [不歪·大保底] ({date_tag})",
            )
            state.guaranteed = False
        elif name in STANDARD_CHAR_CANONICAL:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=False,
                was_small_pity=True,
                label=f"{name} [歪·常驻] ({date_tag})",
            )
            state.guaranteed = True
        else:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=True,
                was_small_pity=True,
                label=f"{name} [不歪·小保底] ({date_tag})",
            )

        state.history.append(record)
        state.pity = 0

    return state


def build_simple_pool_state(
    records: List[GachaRecord],
    initial_pity: int = 0,
    gold_tag: str = "",
) -> PoolState:
    """将无大小保底机制的卡池（如 100% 不歪武器池、新手池、自选池）转换为 PoolState。"""
    state = PoolState(
        pity=initial_pity,
        total_pulls=initial_pity,
    )

    for rec in records:
        state.pity += 1
        state.total_pulls += 1
        if rec.rank_type != "5":
            continue

        name = rec.name or "未知五星"
        date_tag = _short_date(rec.time)
        tag_part = f" [{gold_tag}]" if gold_tag else ""
        state.history.append(
            GoldRecord(
                pity_used=state.pity,
                is_up=True,
                was_small_pity=False,
                label=f"{name}{tag_part} ({date_tag})",
            )
        )
        state.pity = 0

    return state


def print_standard_char_report(
    engine: GachaStatsEngine,
    records: List[GachaRecord],
    cal: Optional[SimplePityCalibration] = None,
) -> None:
    """角色常驻唤取（池 3）专属统计报告：单金评级 + 常驻五星共鸣者图鉴进度 + 四星简报。"""
    cal = cal or SimplePityCalibration()
    config = WUWA_POOL_CONFIG_MAP[Pool.STANDARD_CHARACTER]
    expected_gold = engine.get_expected_pulls(config)
    total = len(records) + cal.initial_pity
    cal_tag = " [已校准]" if cal.configured else ""

    print(f"\n================ [鸣潮 - 角色常驻唤取 (3){cal_tag}] 专属统计报告 ================")
    if total == 0:
        print("  角色常驻池暂无抽卡记录。")
        print("======================================================================\n")
        return

    pity = cal.initial_pity
    golds: List[Tuple[int, str, str]] = []
    four_star_chars = 0
    four_star_weapons = 0

    for rec in records:
        pity += 1
        if rec.rank_type == "4":
            if _is_character_item(rec):
                four_star_chars += 1
            else:
                four_star_weapons += 1
        elif rec.rank_type == "5":
            golds.append((pity, rec.name or "未知五星", _short_date(rec.time)))
            pity = 0

    gold_count = len(golds)
    four_total = four_star_chars + four_star_weapons
    four_rate = (four_total / len(records)) * 100 if records else 0.0

    print(f"  总抽数: {total} 抽   |   当前已垫水位: {pity} / {config.hard_pity} 抽")
    print(
        f"  四星统计: 共 {four_total} 个 (出率 {four_rate:.2f}%) | "
        f"共鸣者 {four_star_chars} 位 / 武器 {four_star_weapons} 把"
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
    for _, name, _ in golds:
        char_counter[STANDARD_CHAR_CANONICAL.get(name, name)] += 1
    collected = sum(1 for k in char_counter if k in STANDARD_CHAR_CANONICAL.values())

    print(f"  总出金数: {gold_count} 金 (综合出金率/含垫抽: {gold_rate:.2f}%)")
    print(f"  平均每金: {avg_gold:.1f} 抽 (理论期望: {expected_gold:.1f} 抽)")
    print(f"  最欧一金: {min_pity} 抽   |   最非一金: {max_pity} 抽")
    print(f"  单金评级: {engine.evaluate_luck(beat_pct)}")
    print("----------------------------------------------------------------------")
    print(f"  常驻五星共鸣者图鉴进度: {collected}/{STANDARD_CHAR_TOTAL} 位")
    if char_counter:
        summary = "、".join(f"{name}×{cnt}" for name, cnt in char_counter.most_common())
        print(f"  已出五星共鸣者: {summary}")
    print("----------------------------------------------------------------------")
    print("  出金历史记录:")
    for idx, (p, name, date_tag) in enumerate(golds, start=1):
        bar = engine.format_pity_bar(p, config.hard_pity)
        print(f"   第 {idx:>2} 金 | {p:>2} 抽 [{bar}] {name} ({date_tag})")
    print("======================================================================\n")


def print_standard_weapon_report(
    engine: GachaStatsEngine,
    records: List[GachaRecord],
    cal: Optional[SimplePityCalibration] = None,
) -> None:
    """武器常驻唤取（池 4）专属统计报告：单金评级 + 常驻五星武器图鉴进度 + 四星简报。"""
    cal = cal or SimplePityCalibration()
    config = WUWA_POOL_CONFIG_MAP[Pool.STANDARD_WEAPON]
    expected_gold = engine.get_expected_pulls(config)
    total = len(records) + cal.initial_pity
    cal_tag = " [已校准]" if cal.configured else ""

    print(f"\n================ [鸣潮 - 武器常驻唤取 (4){cal_tag}] 专属统计报告 ================")
    if total == 0:
        print("  武器常驻池暂无抽卡记录。")
        print("======================================================================\n")
        return

    pity = cal.initial_pity
    golds: List[Tuple[int, str, str]] = []
    four_star_chars = 0
    four_star_weapons = 0

    for rec in records:
        pity += 1
        if rec.rank_type == "4":
            if _is_character_item(rec):
                four_star_chars += 1
            else:
                four_star_weapons += 1
        elif rec.rank_type == "5":
            golds.append((pity, rec.name or "未知五星", _short_date(rec.time)))
            pity = 0

    gold_count = len(golds)
    four_total = four_star_chars + four_star_weapons
    four_rate = (four_total / len(records)) * 100 if records else 0.0

    print(f"  总抽数: {total} 抽   |   当前已垫水位: {pity} / {config.hard_pity} 抽")
    print(
        f"  四星统计: 共 {four_total} 个 (出率 {four_rate:.2f}%) | "
        f"共鸣者 {four_star_chars} 位 / 武器 {four_star_weapons} 把"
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

    weapon_counter: Counter = Counter()
    for _, name, _ in golds:
        weapon_counter[STANDARD_WEAPON_CANONICAL.get(name, name)] += 1
    collected = sum(1 for k in weapon_counter if k in STANDARD_WEAPON_CANONICAL.values())

    print(f"  总出金数: {gold_count} 金 (综合出金率/含垫抽: {gold_rate:.2f}%)")
    print(f"  平均每金: {avg_gold:.1f} 抽 (理论期望: {expected_gold:.1f} 抽)")
    print(f"  最欧一金: {min_pity} 抽   |   最非一金: {max_pity} 抽")
    print(f"  单金评级: {engine.evaluate_luck(beat_pct)}")
    print("----------------------------------------------------------------------")
    print(f"  常驻五星武器图鉴进度: {collected}/{STANDARD_WEAPON_TOTAL} 把（冬湖烟波 + 共生武装）")
    if weapon_counter:
        summary = "、".join(f"{name}×{cnt}" for name, cnt in weapon_counter.most_common())
        print(f"  已出五星武器: {summary}")
    print("----------------------------------------------------------------------")
    print("  出金历史记录:")
    for idx, (p, name, date_tag) in enumerate(golds, start=1):
        bar = engine.format_pity_bar(p, config.hard_pity)
        print(f"   第 {idx:>2} 金 | {p:>2} 抽 [{bar}] {name} ({date_tag})")
    print("======================================================================\n")


def print_account_report(
    account: AccountData,
    calibration: Optional[AccountCalibration] = None,
    pool_filter: str = "all",
) -> None:
    """打印指定鸣潮账号的全量或单池抽卡分析报告（自动应用本地校准配置）。"""
    uid = account.uid or "未知"
    cal = calibration or AccountCalibration(uid=uid)
    records = account.records
    grouped = group_records_by_pool(records)

    total_all = len(records)
    currency_total = total_all * COST_PER_PULL
    time_range = "暂无"
    if records:
        times = [r.time for r in records if r.time]
        if times:
            time_range = f"{_short_date(min(times))} ~ {_short_date(max(times))}"

    cal_flags = []
    if cal.character.configured:
        cal_flags.append("角色活动池")
    if cal.weapon.configured:
        cal_flags.append("武器活动池")
    if cal.standard_char.configured:
        cal_flags.append("角色常驻池")
    if cal.standard_weapon.configured:
        cal_flags.append("武器常驻池")
    cal_summary = "、".join(cal_flags) if cal_flags else "未校准（可在主菜单 [4] 设置）"

    print("\n" + "=" * 64)
    print(f"  鸣潮账号抽卡总览  |  UID: {uid}")
    print(f"  记录时间跨度: {time_range}")
    print(f"  本地记录抽数: {total_all} 抽  (约合 {currency_total:,} {CURRENCY_NAME})")
    print(f"  已启用校准项: {cal_summary}")
    print("-" * 64)

    init_pity_map = {
        "1": cal.character.initial_pity,
        "2": cal.weapon.initial_pity,
        "3": cal.standard_char.initial_pity,
        "4": cal.standard_weapon.initial_pity,
    }
    always_show = {"1", "2", "3", "4"}
    known_codes = [code for code, _ in ALL_GACHA_POOLS]
    extra_codes = sorted(c for c in grouped if c not in POOL_DISPLAY_NAMES)
    overview_pools = [(code, POOL_DISPLAY_NAMES[code]) for code in known_codes] + [
        (code, f"其他卡池({code})") for code in extra_codes
    ]

    for pool_code, pool_name in overview_pools:
        pool_recs = grouped.get(pool_code, [])
        if not pool_recs and pool_code not in always_show:
            continue
        five_stars = sum(1 for r in pool_recs if r.rank_type == "5")
        pity = 0
        for r in reversed(pool_recs):
            if r.rank_type == "5":
                break
            pity += 1
        if five_stars == 0:
            pity += init_pity_map.get(pool_code, 0)
        print(
            f"  {pool_name:<10} | 共 {len(pool_recs):>4} 抽 | "
            f"出金 {five_stars:>3} 个 | 当前已垫 {pity:>2} 抽"
        )
    print("=" * 64)

    engine = GachaStatsEngine()

    # 1. 角色活动唤取（1）：50/50 大小保底综合评级
    if pool_filter in ("all", "1") and (grouped.get("1") or cal.character.initial_pity > 0):
        char_cfg = WUWA_POOL_CONFIG_MAP[Pool.CHARACTER]
        char_state = build_character_pool_state(grouped.get("1", []), cal.character)
        title = "鸣潮 - 角色活动唤取 (1)" + (" [已校准]" if cal.character.configured else "")
        engine.render_pool_stats(char_cfg, char_state, title=title)

    # 2. 武器活动唤取（2）：100% 不歪，单金即 UP 评级
    if pool_filter in ("all", "2") and (grouped.get("2") or cal.weapon.initial_pity > 0):
        weapon_cfg = WUWA_POOL_CONFIG_MAP[Pool.WEAPON]
        weapon_state = build_simple_pool_state(
            grouped.get("2", []),
            initial_pity=cal.weapon.initial_pity,
            gold_tag="限定UP·不歪",
        )
        title = "鸣潮 - 武器活动唤取 (2)" + (" [已校准]" if cal.weapon.configured else "")
        engine.render_pool_stats(weapon_cfg, weapon_state, title=title)

    # 3. 角色常驻唤取（3）
    if pool_filter in ("all", "3") and (
        grouped.get("3") or pool_filter == "3" or cal.standard_char.initial_pity > 0
    ):
        print_standard_char_report(engine, grouped.get("3", []), cal.standard_char)

    # 4. 武器常驻唤取（4）
    if pool_filter in ("all", "4") and (
        grouped.get("4") or pool_filter == "4" or cal.standard_weapon.initial_pity > 0
    ):
        print_standard_weapon_report(engine, grouped.get("4", []), cal.standard_weapon)

    # 5. 新手池 / 自选池 / 旅途伊始 / 联动 / 返场及其他扩展池（5..13 及未来新池）
    if pool_filter in ("all", "special"):
        special_codes = [code for code, _ in overview_pools if code not in always_show]
        any_special = False
        for pool_code in special_codes:
            pool_recs = grouped.get(pool_code, [])
            if not pool_recs:
                continue
            any_special = True
            pool_name = POOL_DISPLAY_NAMES.get(pool_code, f"卡池 {pool_code}")
            if pool_code == "5":
                cfg = WUWA_POOL_CONFIG_MAP[Pool.NOVICE]
                state = build_simple_pool_state(pool_recs, gold_tag="新手五星")
                engine.render_pool_stats(cfg, state, title=f"鸣潮 - {pool_name} ({pool_code})")
            elif pool_code in FIFTY_FIFTY_CHAR_POOL_TYPES:
                cfg = WUWA_POOL_CONFIG_MAP[Pool.CHARACTER]
                state = build_character_pool_state(pool_recs)
                engine.render_pool_stats(cfg, state, title=f"鸣潮 - {pool_name} ({pool_code})")
            elif pool_code in GUARANTEED_WEAPON_POOL_TYPES:
                cfg = WUWA_POOL_CONFIG_MAP[Pool.WEAPON]
                state = build_simple_pool_state(pool_recs, gold_tag="限定UP·不歪")
                engine.render_pool_stats(cfg, state, title=f"鸣潮 - {pool_name} ({pool_code})")
            else:
                cfg = WUWA_POOL_CONFIG_MAP[Pool.STANDARD_CHARACTER]
                state = build_simple_pool_state(pool_recs, gold_tag="自选/定向五星")
                engine.render_pool_stats(cfg, state, title=f"鸣潮 - {pool_name} ({pool_code})")
        if pool_filter == "special" and not any_special:
            print("\n该账号暂无新手/自选/特殊活动唤取记录。\n")
