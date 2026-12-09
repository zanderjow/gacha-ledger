"""鸣潮卡池规则、概率曲线、池号映射与常驻图鉴配置。"""

from typing import Dict, List, Set, Tuple

from core.models import Pool, PoolConfig


GAME_ID = "wuwa"
DISPLAY_NAME = "鸣潮"
CURRENCY_NAME = "星声"
COST_PER_PULL = 160


def _wuwa_standard_rate(pity: int) -> float:
    """鸣潮 80 抽硬保底五星概率曲线（基于大样本实测分段软保底模型）。

    - 第 1~65 抽：基础概率 0.8%
    - 第 66~70 抽：每抽 +4%（4.8% ~ 20.8%）
    - 第 71~75 抽：每抽 +8%（28.8% ~ 60.8%）
    - 第 76~78 抽：每抽 +10%（70.8% ~ 90.8%）
    - 第 79~80 抽：100%（官方标称 80 抽保底，实测第 79 抽达 100%）
    动态推导单金期望约 54.10 抽（综合出金率约 1.848%），50/50 角色池 UP 期望约 81.15 抽。
    """
    if pity <= 65:
        return 0.008
    if pity <= 70:
        return 0.008 + (pity - 65) * 0.04
    if pity <= 75:
        return 0.208 + (pity - 70) * 0.08
    if pity <= 78:
        return 0.608 + (pity - 75) * 0.10
    return 1.0


def _wuwa_novice_rate(pity: int) -> float:
    """新手唤取池 50 抽硬保底概率曲线（前 49 抽基础 0.8%，第 50 抽必出五星）。"""
    if pity < 50:
        return 0.008
    return 1.0


_BUCKETS_80: Tuple[Tuple[int, int], ...] = (
    (1, 10),
    (11, 30),
    (31, 50),
    (51, 65),
    (66, 72),
    (73, 80),
)

_BUCKETS_50: Tuple[Tuple[int, int], ...] = (
    (1, 10),
    (11, 20),
    (21, 30),
    (31, 40),
    (41, 50),
)


WUWA_POOL_CONFIGS: List[PoolConfig] = [
    PoolConfig(
        game_id=GAME_ID,
        pool=Pool.CHARACTER,
        display_name="鸣潮 - 角色活动唤取",
        hard_pity=80,
        rate_fn=_wuwa_standard_rate,
        pity_mechanism="fifty_fifty",
        histogram_buckets=_BUCKETS_80,
    ),
    PoolConfig(
        game_id=GAME_ID,
        pool=Pool.WEAPON,
        display_name="鸣潮 - 武器活动唤取",
        hard_pity=80,
        rate_fn=_wuwa_standard_rate,
        pity_mechanism="none",
        histogram_buckets=_BUCKETS_80,
        pity_note="100% 必出当期 UP 武器（不歪，按单金概率评级）",
    ),
    PoolConfig(
        game_id=GAME_ID,
        pool=Pool.STANDARD_CHARACTER,
        display_name="鸣潮 - 角色常驻唤取",
        hard_pity=80,
        rate_fn=_wuwa_standard_rate,
        pity_mechanism="none",
        histogram_buckets=_BUCKETS_80,
        pity_note="常驻角色池（无大小保底，按单金概率评级）",
    ),
    PoolConfig(
        game_id=GAME_ID,
        pool=Pool.STANDARD_WEAPON,
        display_name="鸣潮 - 武器常驻唤取",
        hard_pity=80,
        rate_fn=_wuwa_standard_rate,
        pity_mechanism="none",
        histogram_buckets=_BUCKETS_80,
        pity_note="常驻武器自选池（100% 定向，按单金概率评级）",
    ),
]

WUWA_NOVICE_POOL_CONFIG = PoolConfig(
    game_id=GAME_ID,
    pool=Pool.NOVICE,
    display_name="鸣潮 - 新手唤取",
    hard_pity=50,
    rate_fn=_wuwa_novice_rate,
    pity_mechanism="none",
    histogram_buckets=_BUCKETS_50,
    pity_note="新手 50 抽保底池（8 折十连，出金后关闭）",
)

WUWA_POOL_CONFIG_MAP: Dict[Pool, PoolConfig] = {
    cfg.pool: cfg for cfg in WUWA_POOL_CONFIGS
}
WUWA_POOL_CONFIG_MAP[Pool.NOVICE] = WUWA_NOVICE_POOL_CONFIG


# 官方 /gacha/record/query 接口的 cardPoolType 枚举（核心常驻/限定池 + 扩展活动池）
CORE_GACHA_POOLS: Tuple[Tuple[str, str], ...] = (
    ("1", "角色活动唤取"),
    ("2", "武器活动唤取"),
    ("3", "角色常驻唤取"),
    ("4", "武器常驻唤取"),
    ("5", "新手唤取"),
    ("6", "新手自选唤取"),
)

EXTENDED_GACHA_POOLS: Tuple[Tuple[str, str], ...] = (
    ("7", "感恩定向唤取"),
    ("8", "旅途伊始·角色唤取"),
    ("9", "旅途伊始·武器唤取"),
    ("10", "联动角色唤取"),
    ("11", "联动武器唤取"),
    ("12", "返场角色唤取"),
    ("13", "返场武器唤取"),
)

ALL_GACHA_POOLS: Tuple[Tuple[str, str], ...] = CORE_GACHA_POOLS + EXTENDED_GACHA_POOLS
POOL_DISPLAY_NAMES: Dict[str, str] = dict(ALL_GACHA_POOLS)

# 具有 50/50 大小保底机制的角色限定池类型
FIFTY_FIFTY_CHAR_POOL_TYPES: Set[str] = {"1", "8", "10", "12"}
# 100% 不歪的武器限定池类型
GUARANTEED_WEAPON_POOL_TYPES: Set[str] = {"2", "9", "11", "13"}

# 中英文卡池名称 -> cardPoolType 映射（兼容官方响应文本或第三方导入文件中的名称）
POOL_NAME_TO_TYPE: Dict[str, str] = {
    "角色活动唤取": "1",
    "Featured Resonator Convene": "1",
    "武器活动唤取": "2",
    "Featured Weapon Convene": "2",
    "角色常驻唤取": "3",
    "Standard Resonator Convene": "3",
    "武器常驻唤取": "4",
    "Standard Weapon Convene": "4",
    "新手唤取": "5",
    "Novice Convene": "5",
    "新手自选唤取": "6",
    "Beginner's Choice Convene": "6",
    "感恩定向唤取": "7",
    "Giveback Custom Convene": "7",
    "旅途伊始·角色唤取": "8",
    "New Voyage Resonator Convene": "8",
    "旅途伊始·武器唤取": "9",
    "New Voyage Weapon Convene": "9",
}

VIEW_SCOPES: List[Tuple[str, str, str]] = [
    ("1", "角色活动池", "1"),
    ("2", "武器活动池", "2"),
    ("3", "角色常驻池", "3"),
    ("4", "武器常驻池", "4"),
    ("5", "新手/自选/特殊池", "special"),
]


# 鸣潮常驻五星共鸣者（共 5 位，支持中英文映射）
STANDARD_CHAR_CANONICAL: Dict[str, str] = {
    "维里奈": "维里奈",
    "Verina": "维里奈",
    "安可": "安可",
    "Encore": "安可",
    "卡卡罗": "卡卡罗",
    "Calcharo": "卡卡罗",
    "鉴心": "鉴心",
    "Jianxin": "鉴心",
    "凌阳": "凌阳",
    "Lingyang": "凌阳",
}
STANDARD_CHAR_TOTAL = len(set(STANDARD_CHAR_CANONICAL.values()))


# 鸣潮常驻五星武器（共 10 把：冬湖烟波系列 5 把 + 3.0 共生武装系列 5 把）
STANDARD_WEAPON_CANONICAL: Dict[str, str] = {
    # 冬湖烟波系列（开服常驻）
    "千古洑流": "千古洑流",
    "Emerald of Genesis": "千古洑流",
    "浩境粼光": "浩境粼光",
    "Lustrous Razor": "浩境粼光",
    "停驻之烟": "停驻之烟",
    "Static Mist": "停驻之烟",
    "漪澜浮录": "漪澜浮录",
    "Cosmic Ripples": "漪澜浮录",
    "擎渊怒涛": "擎渊怒涛",
    "Abyss Surges": "擎渊怒涛",
    # 共生武装系列（3.0 新增常驻）
    "源能机锋": "源能机锋",
    "Radiance Cleaver": "源能机锋",
    "镭射切变": "镭射切变",
    "Laser Shearer": "镭射切变",
    "相位涟漪": "相位涟漪",
    "Phasic Homogenizer": "相位涟漪",
    "脉冲协臂": "脉冲协臂",
    "Pulsation Bracer": "脉冲协臂",
    "玻色星仪": "玻色星仪",
    "Boson Astrolabe": "玻色星仪",
}
STANDARD_WEAPON_TOTAL = len(set(STANDARD_WEAPON_CANONICAL.values()))
