"""原神卡池规则、概率曲线、池号映射与常驻图鉴配置。"""

from typing import Dict, List, Tuple

from core.models import Pool, PoolConfig


GAME_ID = "genshin"
DISPLAY_NAME = "原神"
CURRENCY_NAME = "原石"
COST_PER_PULL = 160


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


_BUCKETS_90: Tuple[Tuple[int, int], ...] = (
    (1, 10),
    (11, 30),
    (31, 50),
    (51, 73),
    (74, 80),
    (81, 90),
)

_BUCKETS_80: Tuple[Tuple[int, int], ...] = (
    (1, 10),
    (11, 30),
    (31, 50),
    (51, 62),
    (63, 70),
    (71, 80),
)


GENSHIN_POOL_CONFIGS: List[PoolConfig] = [
    PoolConfig(
        game_id=GAME_ID,
        pool=Pool.CHARACTER,
        display_name="原神 - 角色池",
        hard_pity=90,
        rate_fn=_genshin_char_rate,
        pity_mechanism="genshin_char",
        histogram_buckets=_BUCKETS_90,
    ),
    PoolConfig(
        game_id=GAME_ID,
        pool=Pool.WEAPON,
        display_name="原神 - 武器池",
        hard_pity=80,
        rate_fn=_genshin_weapon_rate,
        pity_mechanism="genshin_weapon",
        histogram_buckets=_BUCKETS_80,
    ),
    PoolConfig(
        game_id=GAME_ID,
        pool=Pool.STANDARD,
        display_name="原神 - 常驻池",
        hard_pity=90,
        rate_fn=_genshin_char_rate,
        pity_mechanism="none",
        histogram_buckets=_BUCKETS_90,
    ),
    PoolConfig(
        game_id=GAME_ID,
        pool=Pool.CHRONICLED,
        display_name="原神 - 集录池",
        hard_pity=90,
        rate_fn=_genshin_char_rate,
        pity_mechanism="genshin_chronicled",
        histogram_buckets=_BUCKETS_90,
    ),
]

GENSHIN_POOL_CONFIG_MAP: Dict[Pool, PoolConfig] = {cfg.pool: cfg for cfg in GENSHIN_POOL_CONFIGS}

# 官方抽卡接口的卡池类型（301 会自动包含双角色池 400 的记录）
GACHA_POOLS: Tuple[Tuple[str, str], ...] = (
    ("301", "角色活动祈愿"),
    ("302", "武器活动祈愿"),
    ("200", "常驻祈愿"),
    ("500", "集录祈愿"),
    ("100", "新手祈愿"),
)

POOL_DISPLAY_NAMES: Dict[str, str] = dict(GACHA_POOLS)

VIEW_SCOPES: List[Tuple[str, str, str]] = [
    ("1", "角色池", "301"),
    ("2", "武器池", "302"),
    ("3", "常驻池", "200"),
    ("4", "集录池", "500"),
]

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
