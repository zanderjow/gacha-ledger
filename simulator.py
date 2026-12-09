"""抽卡模拟器（支持注入随机源便于测试，复用 models 与 stats_engine）。"""

import random
from typing import Dict, List, Optional, Tuple

from models import (
    Action,
    GAME_NAMES,
    Game,
    GoldRecord,
    POOL_NAMES,
    PULL_COUNTS,
    Pool,
    PoolState,
    PullResult,
    get_pool_config,
)
from stats_engine import GachaStatsEngine


class GachaSimulator:
    """职责单一的抽卡状态机模拟器。"""

    def __init__(
        self,
        rng: Optional[random.Random] = None,
        stats_engine: Optional[GachaStatsEngine] = None,
    ) -> None:
        # 默认使用操作系统硬件熵源；测试时可传入 random.Random(seed) 保证可复现
        self.rng = rng if rng is not None else random.SystemRandom()
        self.stats = stats_engine if stats_engine is not None else GachaStatsEngine()
        self.states: Dict[Tuple[Game, Pool], PoolState] = {}

    def get_state(self, game: Game, pool: Pool) -> PoolState:
        key = (game, pool)
        if key not in self.states:
            self.states[key] = PoolState()
        return self.states[key]

    def pull(self, game: Game, pool: Pool, count: int) -> PullResult:
        """执行指定抽数的模拟抽卡，返回结构化 PullResult。"""
        config = get_pool_config(game, pool)
        state = self.get_state(game, pool)
        gold_records: List[GoldRecord] = []

        for step in range(1, count + 1):
            state.pity += 1
            state.total_pulls += 1
            rate = config.rate_fn(state.pity)

            if self.rng.random() >= rate:
                continue

            pity_used = state.pity
            record = GoldRecord(
                pity_used=pity_used,
                is_up=True,
                was_small_pity=False,
                radiance=False,
                label="限定UP（不歪）" if config.pity_mechanism != "none" else "五星出金",
                step_in_pull=step,
            )

            if config.pity_mechanism == "genshin_char":
                self._resolve_genshin_char_gold(state, record)
            elif config.pity_mechanism == "genshin_weapon":
                self._resolve_genshin_weapon_gold(state, record)

            state.history.append(record)
            gold_records.append(record)
            state.pity = 0

        return PullResult(
            game=game,
            pool=pool,
            gold_records=gold_records,
            remaining_pity=state.pity,
        )

    def _resolve_genshin_char_gold(self, state: PoolState, record: GoldRecord) -> None:
        if state.guaranteed:
            record.outcome_text = "不歪（大保底）"
            record.label = "不歪（大保底）"
            state.guaranteed = False
        else:
            record.was_small_pity = True
            counter = state.radiance_counter
            if counter >= 3:
                record.outcome_text = "不歪"
                record.radiance = True
                record.label = "不歪 ✨【捕获明光】"
                state.radiance_counter = 1
            else:
                r = self.rng.random()
                radiance_prob = 0.05 if counter == 2 else 0.00018
                if r < 0.50:
                    record.outcome_text = "不歪"
                    record.label = "不歪（小保底）"
                    state.radiance_counter = max(0, counter - 1)
                elif r < 0.50 + radiance_prob:
                    record.outcome_text = "不歪"
                    record.radiance = True
                    record.label = "不歪 ✨【捕获明光】"
                    state.radiance_counter = 0 if counter == 0 else 1
                else:
                    record.outcome_text = "歪"
                    record.is_up = False
                    record.label = "歪（常驻）"
                    state.guaranteed = True
                    state.radiance_counter += 1

        record.radiance_counter_after = state.radiance_counter

    def _resolve_genshin_weapon_gold(self, state: PoolState, record: GoldRecord) -> None:
        if state.guaranteed:
            record.outcome_text = "不歪（命定值满 1/1 必出定轨）"
            record.label = "不歪（满定轨）"
            state.guaranteed = False
        else:
            record.was_small_pity = True
            r = self.rng.random()
            if r < 0.375:
                record.outcome_text = "不歪（37.5% 直接出定轨）"
                record.label = "不歪（直出定轨）"
            elif r < 0.75:
                record.outcome_text = "歪（另一把UP武器，命定值 1/1）"
                record.is_up = False
                record.label = "歪（另一把UP）"
                state.guaranteed = True
            else:
                record.outcome_text = "歪（常驻五星武器，命定值 1/1）"
                record.is_up = False
                record.label = "歪（常驻武器）"
                state.guaranteed = True

    def print_stats(self, game: Game, pool: Pool) -> None:
        config = get_pool_config(game, pool)
        state = self.get_state(game, pool)
        self.stats.render_pool_stats(config, state)


def run_simulator_cli() -> None:
    """交互式命令行抽卡模拟器入口。"""
    sim = GachaSimulator()
    last_pull_args: Optional[Tuple[Game, Pool, Action]] = None

    print("\n====== 抽卡模拟器 ======")
    print("参数枚举（用空格分隔，例如：1 1 2）：")
    print("  游戏: [1] 原神    [2] 蓝原")
    print("  卡池: [1] 角色池  [2] 武器池  [3] 常驻池(仅原神)")
    print("  操作: [1] 单抽    [2] 十连    [3] 查看统计报告")
    print("提示: 直接按回车可重复上次抽卡，输入 0 返回上级菜单。\n")

    while True:
        try:
            raw = input("请输入 [游戏 卡池 操作] > ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n已返回。")
            break

        if raw == "0":
            print("已返回。")
            break

        if raw == "":
            if last_pull_args is None:
                print("请先输入一次抽卡参数，例如：1 1 2")
                continue
            game, pool, action = last_pull_args
        else:
            parts = raw.split()
            if len(parts) != 3:
                print("输入格式有误，请输入 3 个数字并用空格隔开（例如：1 1 2 或 1 1 3）")
                continue
            try:
                game = Game(int(parts[0]))
                pool = Pool(int(parts[1]))
                action = Action(int(parts[2]))
                get_pool_config(game, pool)
            except ValueError:
                print("参数组合有误，请检查游戏、卡池和操作编号。")
                continue

            if action in (Action.SINGLE, Action.TEN):
                last_pull_args = (game, pool, action)

        if action == Action.STATS:
            sim.print_stats(game, pool)
            continue

        res = sim.pull(game, pool, PULL_COUNTS[action])
        game_name = GAME_NAMES[res.game]
        pool_name = POOL_NAMES[res.pool]
        if res.has_gold:
            print(f"★ 出金了！[{game_name}-{pool_name}]")
            for item in res.gold_records:
                extra = f" | 结果: {item.outcome_text}" if item.outcome_text else ""
                if item.radiance:
                    extra += " ✨【触发捕获明光！】"
                if item.radiance_counter_after is not None:
                    extra += f" (明光计数: {item.radiance_counter_after}/3)"
                print(f"   -> 第 {item.step_in_pull} 发出金 | 当前抽中次数: {item.pity_used} 抽{extra}")
            print(f"   （出金后剩余水位: {res.remaining_pity}）\n")
        else:
            print(f"未出金 [{game_name}-{pool_name}] | 当前水位: {res.remaining_pity}\n")


if __name__ == "__main__":
    run_simulator_cli()
