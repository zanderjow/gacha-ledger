"""原神抽卡记录分析器：复用 GachaStatsEngine，支持本地校准与全卡池统计。"""

from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from core.models import AccountData, GachaRecord, GoldRecord, Pool, PoolState
from core.stats_engine import GachaStatsEngine
from games.genshin.calibration import (
    AccountCalibration,
    CHRONICLED_OUTCOME_GUARANTEED,
    CHRONICLED_OUTCOME_LOSS,
    CHRONICLED_OUTCOME_WIN,
    CharacterCalibration,
    ChronicledCalibration,
    StandardCalibration,
    WEAPON_OUTCOME_GUARANTEED,
    WEAPON_OUTCOME_LOSS_STD,
    WEAPON_OUTCOME_LOSS_UP,
    WEAPON_OUTCOME_WIN,
    WeaponCalibration,
)
from games.genshin.config import (
    COST_PER_PULL,
    CURRENCY_NAME,
    GENSHIN_POOL_CONFIG_MAP,
    POOL_DISPLAY_NAMES,
    STANDARD_CHAR_CANONICAL,
    STANDARD_CHAR_TOTAL,
    STANDARD_CHAR_UP_WINDOWS,
    STANDARD_WEAPON_CANONICAL,
    STANDARD_WEAPON_TOTAL,
)


_CHAR_ITEM_TYPES: Set[str] = {"角色", "Character"}


def _is_character_item(rec: GachaRecord) -> bool:
    item_type = rec.item_type.strip()
    if item_type:
        return item_type in _CHAR_ITEM_TYPES
    return rec.name in STANDARD_CHAR_CANONICAL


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


def _record_sort_key(rec: GachaRecord) -> Tuple[int, int, str]:
    if rec.record_id.isdigit():
        return (0, int(rec.record_id), rec.record_id)
    return (1, 0, rec.record_id)


def group_records_by_pool(records: List[GachaRecord]) -> Dict[str, List[GachaRecord]]:
    """按 pool_type 分组，并保证组内按 record_id 升序（从最早到最新）。"""
    grouped: Dict[str, List[GachaRecord]] = defaultdict(list)
    for rec in records:
        pool_type = rec.pool_type or rec.raw_pool_type
        if pool_type == "400":
            pool_type = "301"
        if pool_type:
            grouped[pool_type].append(rec)

    for pool_type in grouped:
        grouped[pool_type].sort(key=_record_sort_key)
    return grouped


def list_character_small_pity_wins(
    records: List[GachaRecord],
    initial_pity: int = 0,
    initial_guaranteed: bool = False,
) -> List[Dict[str, Any]]:
    """列出角色池中所有“小保底不歪”的五星出金（仅这些记录可能触发捕获明光，供校准向导使用）。"""
    pity = initial_pity
    guaranteed = initial_guaranteed
    candidates: List[Dict[str, Any]] = []

    for rec in records:
        pity += 1
        if rec.rank_type != "5":
            continue
        name = rec.name or "未知五星"
        pull_time = rec.time
        if guaranteed:
            guaranteed = False
        elif _is_standard_character_loss(name, pull_time):
            guaranteed = True
        else:
            candidates.append(
                {
                    "id": rec.record_id,
                    "name": name,
                    "date": _short_date(pull_time),
                    "pity_used": pity,
                }
            )
        pity = 0
    return candidates


def list_weapon_golds(records: List[GachaRecord], initial_pity: int = 0) -> List[Dict[str, Any]]:
    """按时间顺序列出武器池所有五星出金（供定轨校准向导使用）。"""
    pity = initial_pity
    golds: List[Dict[str, Any]] = []
    for rec in records:
        pity += 1
        if rec.rank_type != "5":
            continue
        name = rec.name or "未知五星"
        golds.append(
            {
                "id": rec.record_id,
                "name": name,
                "date": _short_date(rec.time),
                "pity_used": pity,
                "is_standard": name in STANDARD_WEAPON_CANONICAL,
            }
        )
        pity = 0
    return golds


def list_chronicled_golds(records: List[GachaRecord], initial_pity: int = 0) -> List[Dict[str, Any]]:
    """按时间顺序列出集录祈愿所有五星出金（供集录定轨校准向导使用）。"""
    pity = initial_pity
    golds: List[Dict[str, Any]] = []
    for rec in records:
        pity += 1
        if rec.rank_type != "5":
            continue
        name = rec.name or "未知五星"
        golds.append(
            {
                "id": rec.record_id,
                "name": name,
                "date": _short_date(rec.time),
                "pity_used": pity,
            }
        )
        pity = 0
    return golds


def build_character_pool_state(
    records: List[GachaRecord],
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
        if rec.rank_type != "5":
            continue

        rec_id = rec.record_id
        name = rec.name or "未知五星"
        pull_time = rec.time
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


def _build_epitomized_pool_state(
    records: List[GachaRecord],
    *,
    initial_pity: int,
    initial_guaranteed: bool,
    gold_outcomes: Dict[str, str],
    win_outcome: str,
    loss_outcome: str,
    guaranteed_outcome: str,
    loss_tag: str,
    uncalibrated_tag: str,
    std_loss_outcome: Optional[str] = None,
    std_names: Optional[Dict[str, str]] = None,
) -> Tuple[PoolState, bool]:
    """结合定轨校准配置构建 PoolState（武器池 / 集录池共用），优先尊重显式标注以支持跨期清零。"""
    state = PoolState(
        pity=initial_pity,
        total_pulls=initial_pity,
        guaranteed=initial_guaranteed,
    )
    all_resolved = True

    for rec in records:
        state.pity += 1
        state.total_pulls += 1
        if rec.rank_type != "5":
            continue

        rec_id = rec.record_id
        name = rec.name or "未知五星"
        date_tag = _short_date(rec.time)
        is_std = bool(std_names and name in std_names)
        outcome = gold_outcomes.get(rec_id)

        # 优先尊重显式标注（支持跨期/更换定轨导致的命定值清零）
        if outcome == guaranteed_outcome:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=True,
                was_small_pity=False,
                label=f"{name} [不歪·满定轨] ({date_tag})",
            )
            state.guaranteed = False
        elif outcome == win_outcome:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=True,
                was_small_pity=True,
                label=f"{name} [不歪·直出定轨] ({date_tag})",
            )
            state.guaranteed = False
        elif outcome == loss_outcome:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=False,
                was_small_pity=True,
                label=f"{name} [{loss_tag}] ({date_tag})",
            )
            state.guaranteed = True
        elif std_loss_outcome and outcome == std_loss_outcome:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=False,
                was_small_pity=True,
                label=f"{name} [歪·常驻武器] ({date_tag})",
            )
            state.guaranteed = True
        elif state.guaranteed:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=True,
                was_small_pity=False,
                label=f"{name} [不歪·满定轨] ({date_tag})",
            )
            state.guaranteed = False
        elif std_loss_outcome and is_std:
            record = GoldRecord(
                pity_used=state.pity,
                is_up=False,
                was_small_pity=True,
                label=f"{name} [歪·常驻武器] ({date_tag})",
            )
            state.guaranteed = True
        else:
            all_resolved = False
            record = GoldRecord(
                pity_used=state.pity,
                is_up=True,
                was_small_pity=True,
                label=f"{name} [{uncalibrated_tag}] ({date_tag})",
            )

        state.history.append(record)
        state.pity = 0

    return state, all_resolved


def build_weapon_pool_state(
    records: List[GachaRecord],
    cal: WeaponCalibration,
) -> Tuple[PoolState, bool]:
    """结合武器池定轨校准配置构建 PoolState，返回 (state, 是否所有出金均已完成定轨归属)。"""
    return _build_epitomized_pool_state(
        records,
        initial_pity=cal.initial_pity,
        initial_guaranteed=cal.initial_guaranteed,
        gold_outcomes=cal.gold_outcomes,
        win_outcome=WEAPON_OUTCOME_WIN,
        loss_outcome=WEAPON_OUTCOME_LOSS_UP,
        guaranteed_outcome=WEAPON_OUTCOME_GUARANTEED,
        loss_tag="歪·另一把UP",
        uncalibrated_tag="限定·未校准",
        std_loss_outcome=WEAPON_OUTCOME_LOSS_STD,
        std_names=STANDARD_WEAPON_CANONICAL,
    )


def build_chronicled_pool_state(
    records: List[GachaRecord],
    cal: ChronicledCalibration,
) -> Tuple[PoolState, bool]:
    """结合集录池定轨校准配置构建 PoolState，返回 (state, 是否所有出金均已完成定轨归属)。"""
    return _build_epitomized_pool_state(
        records,
        initial_pity=cal.initial_pity,
        initial_guaranteed=cal.initial_guaranteed,
        gold_outcomes=cal.gold_outcomes,
        win_outcome=CHRONICLED_OUTCOME_WIN,
        loss_outcome=CHRONICLED_OUTCOME_LOSS,
        guaranteed_outcome=CHRONICLED_OUTCOME_GUARANTEED,
        loss_tag="歪·非定轨",
        uncalibrated_tag="集录·未校准",
    )


def _print_weapon_or_chronicled_report(
    engine: GachaStatsEngine,
    title: str,
    records: List[GachaRecord],
    pool_enum: Pool,
    initial_pity: int = 0,
    mark_standard_weapon: bool = False,
) -> None:
    """输出未校准武器池 / 集录池报告（按单金概率精确评级）。"""
    config = GENSHIN_POOL_CONFIG_MAP[pool_enum]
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
        if rec.rank_type == "5":
            name = rec.name or "未知五星"
            date_tag = _short_date(rec.time)
            tag = ""
            if mark_standard_weapon:
                tag = " [常驻]" if name in STANDARD_WEAPON_CANONICAL else " [限定]"
            golds.append((pity, f"{name}{tag} ({date_tag})"))
            pity = 0

    gold_count = len(golds)
    print(f"  总抽数: {total} 抽   |   当前已垫水位: {pity} / {config.hard_pity} 抽")
    if mark_standard_weapon:
        print("  说明: 尚未完成武器定轨校准，当前按单金抽数评级（可在主菜单 [4] 校准以解锁综合评级）。")
    elif pool_enum == Pool.CHRONICLED:
        print("  说明: 尚未完成集录定轨校准，当前按单金抽数评级（可在主菜单 [4] 校准以解锁综合评级）。")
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
    records: List[GachaRecord],
    cal: Optional[StandardCalibration] = None,
) -> None:
    """常驻池（200）专属统计报告：单金欧非评级 + 角色/武器分布 + 图鉴进度 + 四星简报。"""
    cal = cal or StandardCalibration()
    config = GENSHIN_POOL_CONFIG_MAP[Pool.STANDARD]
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
        rank = rec.rank_type
        is_char = _is_character_item(rec)
        if rank == "4":
            if is_char:
                four_star_chars += 1
            else:
                four_star_weapons += 1
        elif rank == "5":
            name = rec.name or "未知五星"
            date_tag = _short_date(rec.time)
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
    account: AccountData,
    calibration: Optional[AccountCalibration] = None,
    pool_filter: str = "all",
) -> None:
    """打印指定账号的全量或单池抽卡分析报告（自动应用本地校准配置）。"""
    uid = account.uid or "未知"
    cal = calibration or AccountCalibration(uid=uid)
    records = account.records
    grouped = group_records_by_pool(records)

    total_all = len(records)
    currency_total = total_all * COST_PER_PULL
    time_range = "暂无"
    if records:
        sorted_all = sorted(records, key=_record_sort_key)
        time_range = f"{_short_date(sorted_all[0].time)} ~ {_short_date(sorted_all[-1].time)}"

    cal_flags = []
    if cal.character.configured:
        cal_flags.append("角色池")
    if cal.weapon.configured:
        cal_flags.append("武器池")
    if cal.chronicled.configured:
        cal_flags.append("集录池")
    if cal.standard.configured:
        cal_flags.append("常驻池")
    cal_summary = "、".join(cal_flags) if cal_flags else "未校准（可在主菜单 [4] 设置）"

    print("\n" + "=" * 62)
    print(f"  原神账号抽卡总览  |  UID: {uid}")
    print(f"  记录时间跨度: {time_range}")
    print(f"  本地记录抽数: {total_all} 抽  (约合 {currency_total:,} {CURRENCY_NAME})")
    print(f"  已启用校准项: {cal_summary}")
    print("-" * 62)

    init_pity_map = {
        "301": cal.character.initial_pity,
        "302": cal.weapon.initial_pity,
        "200": cal.standard.initial_pity,
        "500": cal.chronicled.initial_pity,
    }
    for pool_code in ("301", "302", "200", "500", "100"):
        pool_recs = grouped.get(pool_code, [])
        if not pool_recs and init_pity_map.get(pool_code, 0) == 0 and pool_code in ("500", "100"):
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
            f"  {POOL_DISPLAY_NAMES[pool_code]:<8} | 共 {len(pool_recs):>4} 抽 | "
            f"出金 {five_stars:>3} 个 | 当前已垫 {pity:>2} 抽"
        )
    print("=" * 62)

    engine = GachaStatsEngine()

    # 1. 角色活动祈愿（301 + 400）
    if pool_filter in ("all", "301") and (grouped.get("301") or cal.character.initial_pity > 0):
        char_cfg = GENSHIN_POOL_CONFIG_MAP[Pool.CHARACTER]
        char_state = build_character_pool_state(grouped.get("301", []), cal.character)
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
            weapon_cfg = GENSHIN_POOL_CONFIG_MAP[Pool.WEAPON]
            weapon_state, all_resolved = build_weapon_pool_state(weapon_recs, cal.weapon)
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
    if pool_filter in ("all", "500") and (grouped.get("500") or cal.chronicled.initial_pity > 0):
        chronicled_recs = grouped.get("500", [])
        if cal.chronicled.configured:
            chronicled_cfg = GENSHIN_POOL_CONFIG_MAP[Pool.CHRONICLED]
            chronicled_state, all_resolved = build_chronicled_pool_state(chronicled_recs, cal.chronicled)
            if all_resolved:
                engine.render_pool_stats(
                    chronicled_cfg,
                    chronicled_state,
                    title="原神 - 集录祈愿 (500) [已校准集录定轨]",
                )
            else:
                _print_weapon_or_chronicled_report(
                    engine,
                    title="原神 - 集录祈愿 (500) [部分未校准]",
                    records=chronicled_recs,
                    pool_enum=Pool.CHRONICLED,
                    initial_pity=cal.chronicled.initial_pity,
                )
        else:
            _print_weapon_or_chronicled_report(
                engine,
                title="原神 - 集录祈愿 (500)",
                records=chronicled_recs,
                pool_enum=Pool.CHRONICLED,
                initial_pity=cal.chronicled.initial_pity,
            )
