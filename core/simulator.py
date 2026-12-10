"""通用抽卡模拟器（支持单抽/十连与大抽数批量模拟，动态读取已注册游戏配置）。"""

import math
import random
import time
from typing import Callable, Dict, List, Optional, Tuple

from core.adapter import get_adapter, get_pool_config
from core.models import (
    Action,
    BatchSimSummary,
    GoldRecord,
    POOL_NAMES,
    PULL_COUNTS,
    Pool,
    PoolConfig,
    PoolState,
    PullResult,
)
from core.stats_engine import GachaStatsEngine


MAX_BATCH_PULLS = 10_000_000


def parse_pull_count(raw: str, max_pulls: int = MAX_BATCH_PULLS) -> int:
    """解析抽数输入，支持纯数字、千分位逗号/下划线以及 w/万/k/千 简写。"""
    text = raw.strip().replace(",", "").replace("_", "")
    if not text:
        raise ValueError("抽数不能为空。")

    multiplier = 1
    suffix = text[-1]
    if suffix in ("w", "W", "万"):
        multiplier = 10_000
        num_part = text[:-1].strip()
    elif suffix in ("k", "K", "千"):
        multiplier = 1_000
        num_part = text[:-1].strip()
    else:
        num_part = text

    if not num_part:
        raise ValueError("抽数格式有误，请输入正整数或如 10w / 100w。")

    try:
        if multiplier == 1:
            count = int(num_part)
        else:
            val = float(num_part)
            if not math.isfinite(val):
                raise ValueError("抽数无效。")
            count = round(val * multiplier)
    except ValueError as exc:
        raise ValueError("抽数格式有误，请输入正整数或如 10w / 100w。") from exc

    if count <= 0:
        raise ValueError("抽数必须大于 0。")
    if count > max_pulls:
        raise ValueError(f"单次批量模拟上限为 {max_pulls:,} 抽。")
    return count


class GachaSimulator:
    """职责单一的通用抽卡状态机模拟器。"""

    def __init__(
        self,
        rng: Optional[random.Random] = None,
        stats_engine: Optional[GachaStatsEngine] = None,
        config_resolver: Optional[Callable[[str, Pool], PoolConfig]] = None,
    ) -> None:
        # 单抽/十连默认使用操作系统硬件熵源；测试时可传入 random.Random(seed) 保证可复现
        self.rng = rng if rng is not None else random.SystemRandom()
        self.stats = stats_engine if stats_engine is not None else GachaStatsEngine()
        self._resolve_config = config_resolver if config_resolver is not None else get_pool_config
        self.states: Dict[Tuple[str, Pool], PoolState] = {}

    def get_state(self, game_id: str, pool: Pool) -> PoolState:
        key = (game_id, pool)
        if key not in self.states:
            self.states[key] = PoolState()
        return self.states[key]

    @staticmethod
    def _resolve_genshin_char_gold(
        state: PoolState,
        rng: random.Random,
    ) -> Tuple[bool, bool, bool, str, str]:
        """推进原神角色池出金状态机，返回 (is_up, was_small_pity, radiance, outcome_text, label)。"""
        if state.guaranteed:
            state.guaranteed = False
            return True, False, False, "不歪（大保底）", "不歪（大保底）"

        counter = state.radiance_counter
        if counter >= 3:
            state.radiance_counter = 1
            return True, True, True, "不歪", "不歪 ✨【捕获明光】"

        r = rng.random()
        radiance_prob = 0.05 if counter == 2 else 0.00018
        if r < 0.50:
            state.radiance_counter = max(0, counter - 1)
            return True, True, False, "不歪", "不歪（小保底）"
        if r < 0.50 + radiance_prob:
            state.radiance_counter = 0 if counter == 0 else 1
            return True, True, True, "不歪", "不歪 ✨【捕获明光】"

        state.guaranteed = True
        state.radiance_counter += 1
        return False, True, False, "歪", "歪（常驻）"

    @staticmethod
    def _resolve_fifty_fifty_gold(
        state: PoolState,
        rng: random.Random,
    ) -> Tuple[bool, bool, bool, str, str]:
        """推进纯 50/50 大小保底出金状态机。"""
        if state.guaranteed:
            state.guaranteed = False
            return True, False, False, "不歪（大保底）", "不歪（大保底）"

        if rng.random() < 0.50:
            return True, True, False, "不歪（小保底）", "不歪（小保底）"

        state.guaranteed = True
        return False, True, False, "歪（常驻）", "歪（常驻）"

    @staticmethod
    def _resolve_genshin_weapon_gold(
        state: PoolState,
        rng: random.Random,
    ) -> Tuple[bool, bool, bool, str, str]:
        """推进原神武器池出金状态机。"""
        if state.guaranteed:
            state.guaranteed = False
            return True, False, False, "不歪（命定值满 1/1 必出定轨）", "不歪（满定轨）"

        r = rng.random()
        if r < 0.375:
            return True, True, False, "不歪（37.5% 直接出定轨）", "不歪（直出定轨）"
        if r < 0.75:
            state.guaranteed = True
            return False, True, False, "歪（另一把UP武器，命定值 1/1）", "歪（另一把UP）"

        state.guaranteed = True
        return False, True, False, "歪（常驻五星武器，命定值 1/1）", "歪（常驻武器）"

    @staticmethod
    def _resolve_genshin_chronicled_gold(
        state: PoolState,
        rng: random.Random,
    ) -> Tuple[bool, bool, bool, str, str]:
        """推进原神集录祈愿出金状态机（50% 直出定轨 + 1/1 命定值）。"""
        if state.guaranteed:
            state.guaranteed = False
            return True, False, False, "不歪（命定值满 1/1 必出定轨）", "不歪（满定轨）"

        if rng.random() < 0.50:
            return True, True, False, "不歪（50% 直接出定轨）", "不歪（直出定轨）"

        state.guaranteed = True
        return False, True, False, "歪（非定轨五星，命定值 1/1）", "歪（非定轨）"

    def _resolve_gold(
        self,
        config: PoolConfig,
        state: PoolState,
        rng: random.Random,
    ) -> Tuple[bool, bool, bool, str, str]:
        if config.pity_mechanism == "genshin_char":
            return self._resolve_genshin_char_gold(state, rng)
        if config.pity_mechanism == "fifty_fifty":
            return self._resolve_fifty_fifty_gold(state, rng)
        if config.pity_mechanism == "genshin_weapon":
            return self._resolve_genshin_weapon_gold(state, rng)
        if config.pity_mechanism == "genshin_chronicled":
            return self._resolve_genshin_chronicled_gold(state, rng)
        return True, False, False, "", "五星出金"

    def pull(self, game_id: str, pool: Pool, count: int) -> PullResult:
        """执行指定抽数的模拟抽卡，返回结构化 PullResult。"""
        config = self._resolve_config(game_id, pool)
        state = self.get_state(game_id, pool)
        gold_records: List[GoldRecord] = []

        for step in range(1, count + 1):
            state.pity += 1
            state.total_pulls += 1
            rate = config.rate_fn(state.pity)

            if self.rng.random() >= rate:
                continue

            pity_used = state.pity
            is_up, was_small_pity, radiance, outcome_text, label = self._resolve_gold(config, state, self.rng)
            record = GoldRecord(
                pity_used=pity_used,
                is_up=is_up,
                was_small_pity=was_small_pity,
                radiance=radiance,
                label=label,
                step_in_pull=step,
                outcome_text=outcome_text,
                radiance_counter_after=state.radiance_counter if config.pity_mechanism == "genshin_char" else None,
            )

            state.history.append(record)
            gold_records.append(record)
            state.pity = 0

        return PullResult(
            game_id=game_id,
            pool=pool,
            gold_records=gold_records,
            remaining_pity=state.pity,
        )

    def simulate_batch(
        self,
        game_id: str,
        pool: Pool,
        count: int,
        rng: Optional[random.Random] = None,
    ) -> BatchSimSummary:
        """在独立沙盒中执行大抽数逐抽模拟（使用 random.Random 与 O(1) 内存聚合）。"""
        if count <= 0 or count > MAX_BATCH_PULLS:
            raise ValueError(f"批量模拟抽数需在 1 ~ {MAX_BATCH_PULLS:,} 之间。")

        config = self._resolve_config(game_id, pool)
        batch_rng = rng if rng is not None else random.Random()
        rand = batch_rng.random

        # 复用 config.rate_fn 预生成查表，避免逐抽函数调用开销
        hard_pity = config.hard_pity
        rates = [config.rate_fn(p) for p in range(hard_pity + 1)]
        pity_counts = [0] * (hard_pity + 1)

        # 独立沙盒状态：始终从 0 水位小保底开始，不污染当前单抽/十连状态
        state = PoolState()
        pity = 0
        gold_count = 0
        up_count = 0
        cost_for_ups = 0
        pulls_since_last_up = 0
        small_pity_count = 0
        small_win_count = 0
        radiance_count = 0
        min_pity = hard_pity
        max_pity = 0
        cur_win_streak = 0
        cur_lose_streak = 0
        max_win_streak = 0
        max_lose_streak = 0

        has_pity_mech = config.pity_mechanism != "none"
        resolve_gold = self._resolve_gold

        t0 = time.perf_counter()
        for _ in range(count):
            pity += 1
            if rand() >= rates[pity]:
                continue

            gold_count += 1
            pity_counts[pity] += 1
            if pity < min_pity:
                min_pity = pity
            if pity > max_pity:
                max_pity = pity

            if has_pity_mech:
                pulls_since_last_up += pity
                is_up, was_small_pity, radiance, _, _ = resolve_gold(config, state, batch_rng)
                if was_small_pity:
                    small_pity_count += 1
                    if is_up:
                        small_win_count += 1
                        cur_win_streak += 1
                        cur_lose_streak = 0
                        if cur_win_streak > max_win_streak:
                            max_win_streak = cur_win_streak
                    else:
                        cur_lose_streak += 1
                        cur_win_streak = 0
                        if cur_lose_streak > max_lose_streak:
                            max_lose_streak = cur_lose_streak
                if radiance:
                    radiance_count += 1
                if is_up:
                    up_count += 1
                    cost_for_ups += pulls_since_last_up
                    pulls_since_last_up = 0
            else:
                up_count += 1
                cost_for_ups += pity

            pity = 0

        elapsed = time.perf_counter() - t0

        return BatchSimSummary(
            game_id=game_id,
            pool=pool,
            total_pulls=count,
            elapsed_seconds=elapsed,
            remaining_pity=pity,
            guaranteed=state.guaranteed,
            radiance_counter=state.radiance_counter,
            gold_count=gold_count,
            up_count=up_count,
            cost_for_ups=cost_for_ups,
            small_pity_count=small_pity_count,
            small_win_count=small_win_count,
            radiance_count=radiance_count,
            min_pity=min_pity if gold_count > 0 else 0,
            max_pity=max_pity,
            max_win_streak=max_win_streak,
            max_lose_streak=max_lose_streak,
            pity_counts=pity_counts,
        )

    def print_batch_stats(self, summary: BatchSimSummary) -> None:
        config = self._resolve_config(summary.game_id, summary.pool)
        self.stats.render_batch_stats(config, summary)

    def print_stats(self, game_id: str, pool: Pool) -> None:
        config = self._resolve_config(game_id, pool)
        state = self.get_state(game_id, pool)
        self.stats.render_pool_stats(config, state)


def run_simulator_cli(game_id: str) -> None:
    """针对当前选中游戏的交互式命令行抽卡模拟器入口。"""
    adapter = get_adapter(game_id)
    if not adapter.capabilities.simulator:
        print(f"\n[{adapter.display_name}] 暂不支持抽卡模拟。")
        return

    pool_configs = adapter.get_pool_configs()
    if not pool_configs:
        print(f"\n[{adapter.display_name}] 暂无可模拟的卡池配置。")
        return

    sim = GachaSimulator()
    last_pull_args: Optional[Tuple[Pool, Action]] = None
    sample_pool = int(pool_configs[0].pool)

    print(f"\n====== 抽卡模拟器 [{adapter.display_name}] ======")
    print(f"参数枚举（用空格分隔，例如：{sample_pool} 2）：")
    pools_desc = "  ".join(
        f"[{int(cfg.pool)}] {POOL_NAMES.get(cfg.pool, cfg.display_name)}"
        for cfg in pool_configs
    )
    print(f"  卡池: {pools_desc}")
    print("  操作: [1] 单抽    [2] 十连    [3] 查看统计报告    [4] 批量模拟")
    print("提示: 直接按回车可重复上次单抽/十连，输入 0 返回上级菜单。\n")

    while True:
        try:
            raw = input("请输入 [卡池 操作] > ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n已返回。")
            break

        if raw == "0":
            print("已返回。")
            break

        batch_count_token: Optional[str] = None
        if raw == "":
            if last_pull_args is None:
                print(f"请先输入一次抽卡参数，例如：{sample_pool} 2")
                continue
            pool, action = last_pull_args
            config = get_pool_config(game_id, pool)
        else:
            parts = raw.split()
            if len(parts) not in (2, 3):
                print(f"输入格式有误，请输入 2 个数字（如 {sample_pool} 2，批量模拟如 {sample_pool} 4 10w）。")
                continue
            try:
                pool = Pool(int(parts[0]))
                action = Action(int(parts[1]))
                config = get_pool_config(game_id, pool)
            except ValueError:
                print("参数组合有误，请检查卡池和操作编号。")
                continue

            if len(parts) == 3:
                if action != Action.BATCH:
                    print("仅操作 [4] 批量模拟支持在第 3 段直接指定抽数。")
                    continue
                batch_count_token = parts[2]

            if action in (Action.SINGLE, Action.TEN):
                last_pull_args = (pool, action)

        if action == Action.STATS:
            sim.print_stats(game_id, pool)
            continue

        if action == Action.BATCH:
            if batch_count_token is None:
                try:
                    batch_count_token = input(
                        "请输入模拟抽数（可用 k/w 简写，上限 1000w，回车取消）> "
                    ).strip()
                except (KeyboardInterrupt, EOFError):
                    print("\n已取消。")
                    continue
                if not batch_count_token:
                    continue

            try:
                batch_count = parse_pull_count(batch_count_token)
            except ValueError as exc:
                print(f"[输入有误] {exc}")
                continue

            print(f"正在模拟 [{config.display_name}] {batch_count:,} 抽，请稍候...")
            summary = sim.simulate_batch(game_id, pool, batch_count)
            sim.print_batch_stats(summary)
            continue

        res = sim.pull(game_id, pool, PULL_COUNTS[action])
        pool_name = POOL_NAMES[res.pool]
        if res.has_gold:
            print(f"★ 出金了！[{adapter.display_name}-{pool_name}]")
            for item in res.gold_records:
                extra = f" | 结果: {item.outcome_text}" if item.outcome_text else ""
                if item.radiance:
                    extra += " ✨【触发捕获明光！】"
                if item.radiance_counter_after is not None:
                    extra += f" (明光计数: {item.radiance_counter_after}/3)"
                print(f"   -> 第 {item.step_in_pull} 发出金 | 当前抽中次数: {item.pity_used} 抽{extra}")
            print(f"   （出金后剩余水位: {res.remaining_pity}）\n")
        else:
            print(f"未出金 [{adapter.display_name}-{pool_name}] | 当前水位: {res.remaining_pity}\n")
