"""核心数据模型、枚举与通用卡池/记录结构。"""

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Callable, Dict, List, Optional, Tuple


class Pool(IntEnum):
    CHARACTER = 1           # 限定角色池
    WEAPON = 2              # 限定武器池
    STANDARD = 3            # 常驻池（混合）
    CHRONICLED = 4          # 集录/自选混池
    STANDARD_CHARACTER = 5  # 常驻角色池（分池游戏）
    STANDARD_WEAPON = 6     # 常驻武器池（分池游戏）
    NOVICE = 7              # 新手池


class Action(IntEnum):
    SINGLE = 1  # 单抽 (1抽)
    TEN = 2     # 十连 (10抽)
    STATS = 3   # 查看统计报告
    BATCH = 4   # 批量模拟（大抽数）


POOL_NAMES: Dict[Pool, str] = {
    Pool.CHARACTER: "角色池",
    Pool.WEAPON: "武器池",
    Pool.STANDARD: "常驻池",
    Pool.CHRONICLED: "集录池",
    Pool.STANDARD_CHARACTER: "常驻角色池",
    Pool.STANDARD_WEAPON: "常驻武器池",
    Pool.NOVICE: "新手池",
}

PULL_COUNTS: Dict[Action, int] = {
    Action.SINGLE: 1,
    Action.TEN: 10,
}


@dataclass(frozen=True)
class PoolConfig:
    """单个卡池的规则描述，替代分散在各处的 if/elif 硬编码。"""

    game_id: str
    pool: Pool
    display_name: str
    hard_pity: int
    rate_fn: Callable[[int], float]
    # 歪/不歪机制类型："none"（无UP或100%不歪）、"fifty_fifty"（50/50大小保底）、
    # "genshin_char"（50%+捕获明光）、"genshin_weapon"（37.5%+1/1定轨）、
    # "genshin_chronicled"（50%+1/1集录定轨）
    pity_mechanism: str = "none"
    histogram_buckets: Optional[Tuple[Tuple[int, int], ...]] = None
    pity_note: str = ""

    @property
    def key(self) -> Tuple[str, Pool]:
        return (self.game_id, self.pool)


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
    guaranteed: bool = False        # 大保底或武器池满定轨状态
    radiance_counter: int = 1       # 原神角色池捕获明光计数器（初始 1，满 3 必触发）
    history: List[GoldRecord] = field(default_factory=list)


@dataclass
class PullResult:
    """单次抽卡操作（单抽/十连）的返回结果。"""

    game_id: str
    pool: Pool
    gold_records: List[GoldRecord]
    remaining_pity: int

    @property
    def has_gold(self) -> bool:
        return len(self.gold_records) > 0


@dataclass
class BatchSimSummary:
    """批量大抽数模拟的轻量聚合结果（O(1) 内存，不保留逐条出金对象）。"""

    game_id: str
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


@dataclass
class GachaRecord:
    """跨游戏统一的内部单条抽卡记录模型。"""

    record_id: str
    pool_type: str
    raw_pool_type: str
    time: str
    name: str
    item_type: str
    rank_type: str
    item_id: str = ""
    count: str = "1"
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "record_id": self.record_id,
            "pool_type": self.pool_type,
            "raw_pool_type": self.raw_pool_type,
            "time": self.time,
            "name": self.name,
            "item_type": self.item_type,
            "rank_type": self.rank_type,
            "item_id": self.item_id,
            "count": self.count,
        }
        if self.extra:
            data["extra"] = dict(self.extra)
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GachaRecord":
        pool_type = str(data.get("pool_type", "")).strip()
        raw_pool_type = str(data.get("raw_pool_type") or pool_type).strip()
        extra_raw = data.get("extra")
        extra = dict(extra_raw) if isinstance(extra_raw, dict) else {}
        return cls(
            record_id=str(data.get("record_id", "")).strip(),
            pool_type=pool_type,
            raw_pool_type=raw_pool_type,
            time=str(data.get("time", "")),
            name=str(data.get("name", "")),
            item_type=str(data.get("item_type", "")),
            rank_type=str(data.get("rank_type", "")),
            item_id=str(data.get("item_id", "")),
            count=str(data.get("count", "1")),
            extra=extra,
        )


@dataclass
class AccountData:
    """单个游戏账号的本地统一存储模型。"""

    game_id: str
    uid: str
    lang: str = "zh-cn"
    timezone: int = 8
    records: List[GachaRecord] = field(default_factory=list)
    updated_at: int = 0


@dataclass
class FetchResult:
    """从游戏官方接口拉取到的增量或全量结果。"""

    uid: str
    lang: str = "zh-cn"
    timezone: int = 8
    records: List[GachaRecord] = field(default_factory=list)
