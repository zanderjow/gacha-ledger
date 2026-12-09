"""游戏适配器协议与全局注册表。"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from core.models import AccountData, FetchResult, GachaRecord, Pool, PoolConfig
from core.storage import DEFAULT_DATA_DIR, merge_records_by_id


@dataclass(frozen=True)
class GameCapabilities:
    """声明单个游戏适配器支持的业务能力。"""

    auto_fetch_platforms: Tuple[str, ...] = ()
    manual_fetch: bool = False
    stats_analysis: bool = False
    calibration: bool = False
    import_external: bool = False
    export_external: bool = False
    simulator: bool = False

    @property
    def auto_fetch(self) -> bool:
        return bool(self.auto_fetch_platforms)


class GameAdapter(ABC):
    """多游戏统一适配器基类。"""

    game_id: str = ""
    display_name: str = ""
    capabilities: GameCapabilities = GameCapabilities()

    auto_fetch_hint: str = ""
    manual_url_hint: str = "请粘贴抽卡记录链接（直接回车取消）> "
    import_format_name: str = "外部记录"
    import_hint: str = ""
    calibration_menu_desc: str = "手动校准"
    export_format_name: str = "标准 JSON"

    @abstractmethod
    def get_pool_configs(self) -> List[PoolConfig]:
        """返回该游戏支持的所有卡池概率曲线配置。"""

    def find_urls_local(self, custom_dir: Optional[str] = None) -> List[Tuple[str, str]]:
        raise NotImplementedError(f"{self.display_name} 暂不支持自动读取本地日志或缓存。")

    def normalize_url(self, raw_url: str) -> Optional[str]:
        raise NotImplementedError(f"{self.display_name} 暂不支持链接校验。")

    def pick_valid_url(self, candidates: List[Tuple[str, str]]) -> Tuple[str, str]:
        raise NotImplementedError(f"{self.display_name} 暂不支持自动验证链接。")

    def probe_uid(self, valid_url: str) -> str:
        raise NotImplementedError(f"{self.display_name} 暂不支持探测 UID。")

    def fetch_records(
        self,
        valid_url: str,
        existing_account: Optional[AccountData] = None,
        incremental: bool = True,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> FetchResult:
        raise NotImplementedError(f"{self.display_name} 暂不支持拉取抽卡记录。")

    def merge_records(
        self,
        existing: List[GachaRecord],
        incoming: List[GachaRecord],
    ) -> Tuple[List[GachaRecord], int]:
        return merge_records_by_id(existing, incoming)

    def get_view_scopes(self) -> List[Tuple[str, str, str]]:
        """返回查看报告时的卡池筛选选项：[(输入编号, 展示名称, pool_filter值), ...]。"""
        return []

    def render_report(
        self,
        account: AccountData,
        data_dir: Path = DEFAULT_DATA_DIR,
        pool_filter: str = "all",
    ) -> None:
        raise NotImplementedError(f"{self.display_name} 暂不支持统计分析。")

    def run_calibration_cli(
        self,
        account: AccountData,
        data_dir: Path = DEFAULT_DATA_DIR,
    ) -> None:
        raise NotImplementedError(f"{self.display_name} 暂不支持手动校准。")

    def import_external_file(
        self,
        file_path: str,
        data_dir: Path = DEFAULT_DATA_DIR,
    ) -> List[Tuple[str, Path, int, int]]:
        raise NotImplementedError(f"{self.display_name} 暂不支持导入外部文件。")

    def export_external_file(
        self,
        account: AccountData,
        output_path: Path,
    ) -> Path:
        raise NotImplementedError(f"{self.display_name} 暂不支持导出外部文件。")


_ADAPTERS: Dict[str, GameAdapter] = {}


def register_adapter(adapter: GameAdapter) -> None:
    """注册游戏适配器（按 game_id 去重覆盖）。"""
    if not adapter.game_id:
        raise ValueError("GameAdapter.game_id 不能为空")
    _ADAPTERS[adapter.game_id] = adapter


def get_adapter(game_id: str) -> GameAdapter:
    adapter = _ADAPTERS.get(game_id)
    if adapter is None:
        raise ValueError(f"未注册的游戏 ID: {game_id}")
    return adapter


def list_adapters() -> List[GameAdapter]:
    return list(_ADAPTERS.values())


def get_game_pool_configs(game_id: str) -> List[PoolConfig]:
    return get_adapter(game_id).get_pool_configs()


def get_pool_config(game_id: str, pool: Pool) -> PoolConfig:
    for cfg in get_game_pool_configs(game_id):
        if cfg.pool == pool:
            return cfg
    raise ValueError(f"不支持的卡池组合: ({game_id}, {pool})")
