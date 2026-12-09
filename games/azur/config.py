"""蓝原卡池概率曲线配置（当前仅支持内置抽卡模拟）。"""

from typing import List, Tuple

from core.models import Pool, PoolConfig


GAME_ID = "azur"
DISPLAY_NAME = "蓝原"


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


_BUCKETS_CHAR: Tuple[Tuple[int, int], ...] = (
    (1, 10),
    (11, 30),
    (31, 50),
    (51, 70),
    (71, 80),
    (81, 90),
)

_BUCKETS_WEAPON: Tuple[Tuple[int, int], ...] = (
    (1, 10),
    (11, 30),
    (31, 50),
    (51, 60),
    (61, 70),
    (71, 80),
)


AZUR_POOL_CONFIGS: List[PoolConfig] = [
    PoolConfig(
        game_id=GAME_ID,
        pool=Pool.CHARACTER,
        display_name="蓝原 - 角色池",
        hard_pity=90,
        rate_fn=_azur_char_rate,
        pity_mechanism="none",
        histogram_buckets=_BUCKETS_CHAR,
    ),
    PoolConfig(
        game_id=GAME_ID,
        pool=Pool.WEAPON,
        display_name="蓝原 - 武器池",
        hard_pity=80,
        rate_fn=_azur_weapon_rate,
        pity_mechanism="none",
        histogram_buckets=_BUCKETS_WEAPON,
    ),
]
