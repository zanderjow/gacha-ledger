"""核心数据模型、枚举与卡池概率曲线配置。"""

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Callable, Dict, List, Optional, Tuple


class Game(IntEnum):
    GENSHIN = 1  # 原神
    AZUR = 2     # 蓝原


class Pool(IntEnum):
    CHARACTER = 1  # 角色池
    WEAPON = 2     # 武器池
    STANDARD = 3   # 常驻池（无 UP）
    CHRONICLED = 4 # 集录祈愿


class Action(IntEnum):
    SINGLE = 1  # 单抽 (1抽)
    TEN = 2     # 十连 (10抽)
    STATS = 3   # 查看统计报告
    BATCH = 4   # 批量模拟（大抽数）


GAME_NAMES: Dict[Game, str] = {
    Game.GENSHIN: "原神",
    Game.AZUR: "蓝原",
}

POOL_NAMES: Dict[Pool, str] = {
    Pool.CHARACTER: "角色池",
    Pool.WEAPON: "武器池",
    Pool.STANDARD: "常驻池",
    Pool.CHRONICLED: "集录池",
}

PULL_COUNTS: Dict[Action, int] = {
    Action.SINGLE: 1,
    Action.TEN: 10,
}


# ---- 各卡池单金概率曲线函数 ----

def _genshin_char_rate(pity: int) -> float:
    """原神 90 抽硬保底曲线（角色池 / 常驻池 / 集录池通用）。"""
    if pity <= 73:
        return 0.006
    if pity <= 89:
        return min(1.0, 0.006 + (pity - 73) * 0.06)
    return 1.0


def _genshin_weapon_rate(pity: int) -> float:
    """原神武器池 80 抽硬保底曲线（63 抽起软保底）。"""
    if pity <= 62:
        return 0.007
    if pity <= 73:
        return 0.007 + (pity - 62) * 0.07
    if pity <= 79:
        return min(1.0, 0.777 + (pity - 73) * 0.035)
    return 1.0


def _azur_char_rate(pity: int) -> float:
    if pity <= 70:
        return 0.008
    if pity <= 80:
        return 0.008 + (pity - 70) * 0.02
    if pity <= 89:
        return min(1.0, 0.208 + (pity - 80) * 0.08)
    return 1.0


def _azur_weapon_rate(pity: int) -> float:
    if pity <= 60:
        return 0.012
    if pity <= 70:
        return 0.012 + (pity - 60) * 0.02
    if pity <= 79:
        return min(1.0, 0.212 + (pity - 70) * 0.08)
    return 1.0


@dataclass(frozen=True)
class PoolConfig:
    """单个卡池的规则描述，替代分散在各处的 if/elif 硬编码。"""

    game: Game
    pool: Pool
    display_name: str
    hard_pity: int
    rate_fn: Callable[[int], float]
    # 歪/不歪机制类型："none"（无UP或100%不歪）、"genshin_char"（50%+捕获明光）、"genshin_weapon"（37.5%+1/1定轨）
    pity_mechanism: str = "none"

    @property
    def key(self) -> Tuple[Game, Pool]:
        return (self.game, self.pool)


POOL_CONFIGS: Dict[Tuple[Game, Pool], PoolConfig] = {
    (Game.GENSHIN, Pool.CHARACTER): PoolConfig(
        game=Game.GENSHIN,
        pool=Pool.CHARACTER,
        display_name="原神 - 角色池",
        hard_pity=90,
        rate_fn=_genshin_char_rate,
        pity_mechanism="genshin_char",
    ),
    (Game.GENSHIN, Pool.WEAPON): PoolConfig(
        game=Game.GENSHIN,
        pool=Pool.WEAPON,
        display_name="原神 - 武器池",
        hard_pity=80,
        rate_fn=_genshin_weapon_rate,
        pity_mechanism="genshin_weapon",
    ),
    (Game.GENSHIN, Pool.STANDARD): PoolConfig(
        game=Game.GENSHIN,
        pool=Pool.STANDARD,
        display_name="原神 - 常驻池",
        hard_pity=90,
        rate_fn=_genshin_char_rate,
        pity_mechanism="none",
    ),
    (Game.GENSHIN, Pool.CHRONICLED): PoolConfig(
        game=Game.GENSHIN,
        pool=Pool.CHRONICLED,
        display_name="原神 - 集录池",
        hard_pity=90,
        rate_fn=_genshin_char_rate,
        pity_mechanism="none",
    ),
    (Game.AZUR, Pool.CHARACTER): PoolConfig(
        game=Game.AZUR,
        pool=Pool.CHARACTER,
        display_name="蓝原 - 角色池",
        hard_pity=90,
        rate_fn=_azur_char_rate,
        pity_mechanism="none",
    ),
    (Game.AZUR, Pool.WEAPON): PoolConfig(
        game=Game.AZUR,
        pool=Pool.WEAPON,
        display_name="蓝原 - 武器池",
        hard_pity=80,
        rate_fn=_azur_weapon_rate,
        pity_mechanism="none",
    ),
}


def get_pool_config(game: Game, pool: Pool) -> PoolConfig:
    cfg = POOL_CONFIGS.get((game, pool))
    if cfg is None:
        raise ValueError(f"不支持的卡池组合: ({game}, {pool})")
    return cfg


@dataclass
class GoldRecord:
    """单次出金的结构化记录（模拟器与真实数据分析共用）。"""

    pity_used: int
    is_up: bool = True
    was_small_pity: bool = False
    radiance: bool = False
    label: str = "限定UP（不歪）"
    step_in_pull: int = 0
    outcome_text: str = ""
    radiance_counter_after: Optional[int] = None


@dataclass
class PoolState:
    """单个卡池的累计抽卡状态。"""

    pity: int = 0
    total_pulls: int = 0
    guaranteed: bool = False        # 原神角色池=大保底；武器池=命定值 1/1
    radiance_counter: int = 1       # 原神角色池捕获明光计数器（初始 1，满 3 必触发）
    history: List[GoldRecord] = field(default_factory=list)


@dataclass
class PullResult:
    """单次抽卡操作（单抽/十连）的返回结果。"""

    game: Game
    pool: Pool
    gold_records: List[GoldRecord]
    remaining_pity: int

    @property
    def has_gold(self) -> bool:
        return len(self.gold_records) > 0


@dataclass
class BatchSimSummary:
    """批量大抽数模拟的轻量聚合结果（O(1) 内存，不保留逐条出金对象）。"""

    game: Game
    pool: Pool
    total_pulls: int
    elapsed_seconds: float
    remaining_pity: int
    guaranteed: bool
    radiance_counter: int
    gold_count: int
    up_count: int
    cost_for_ups: int
    small_pity_count: int
    small_win_count: int
    radiance_count: int
    min_pity: int
    max_pity: int
    max_win_streak: int
    max_lose_streak: int
    pity_counts: List[int]
