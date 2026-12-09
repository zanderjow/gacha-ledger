"""鸣潮游戏适配器实现。"""

from pathlib import Path
from typing import Callable, List, Optional, Tuple

from core.adapter import GameAdapter, GameCapabilities
from core.models import AccountData, FetchResult, GachaRecord, PoolConfig
from core.storage import DEFAULT_DATA_DIR, merge_records_by_overlap
from games.wuwa.analyzer import print_account_report
from games.wuwa.calibration import load_calibration, run_calibration_cli
from games.wuwa.config import (
    DISPLAY_NAME,
    GAME_ID,
    VIEW_SCOPES,
    WUWA_POOL_CONFIGS,
)
from games.wuwa.fetcher import (
    fetch_all_pools,
    pick_valid_url,
    probe_uid,
)
from games.wuwa.importer import export_wwgf_file, import_wuwa_file
from games.wuwa.url_finder import find_wuwa_urls_local, normalize_wuwa_url


class WuwaAdapter(GameAdapter):
    game_id = GAME_ID
    display_name = DISPLAY_NAME
    capabilities = GameCapabilities(
        auto_fetch_platforms=("win32", "darwin"),
        manual_fetch=True,
        stats_analysis=True,
        calibration=True,
        import_external=True,
        export_external=True,
        simulator=True,
    )

    auto_fetch_hint = "请确保已在游戏内打开过一次【唤取 -> 唤取记录】。"
    manual_url_hint = "请粘贴包含 record_id 的鸣潮唤取记录链接（直接回车取消）> "
    import_format_name = "WWGF / WuWa JSON"
    import_hint = "支持 WWGF、WaveTools、Yunzai-Kuro-Plugin、WuWa Tracker 等导出的 JSON 文件。"
    calibration_menu_desc = "起点水位 / 大保底状态"
    export_format_name = "WWGF JSON"

    def get_pool_configs(self) -> List[PoolConfig]:
        return list(WUWA_POOL_CONFIGS)

    def find_urls_local(self, custom_dir: Optional[str] = None) -> List[Tuple[str, str]]:
        return find_wuwa_urls_local(custom_dir=custom_dir)

    def normalize_url(self, raw_url: str) -> Optional[str]:
        return normalize_wuwa_url(raw_url)

    def pick_valid_url(self, candidates: List[Tuple[str, str]]) -> Tuple[str, str]:
        return pick_valid_url(candidates)

    def probe_uid(self, valid_url: str) -> str:
        return probe_uid(valid_url)

    def fetch_records(
        self,
        valid_url: str,
        existing_account: Optional[AccountData] = None,
        incremental: bool = True,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> FetchResult:
        # 鸣潮官方接口单次 POST 返回单池近 6 个月全量记录，增量去重交由 merge_records_by_overlap 处理
        del existing_account, incremental
        return fetch_all_pools(
            base_url=valid_url,
            progress_callback=progress_callback,
        )

    def merge_records(
        self,
        existing: List[GachaRecord],
        incoming: List[GachaRecord],
    ) -> Tuple[List[GachaRecord], int]:
        return merge_records_by_overlap(existing, incoming)

    def get_view_scopes(self) -> List[Tuple[str, str, str]]:
        return list(VIEW_SCOPES)

    def render_report(
        self,
        account: AccountData,
        data_dir: Path = DEFAULT_DATA_DIR,
        pool_filter: str = "all",
    ) -> None:
        cal = load_calibration(account.uid, data_dir=data_dir)
        print_account_report(account, calibration=cal, pool_filter=pool_filter)

    def run_calibration_cli(
        self,
        account: AccountData,
        data_dir: Path = DEFAULT_DATA_DIR,
    ) -> None:
        run_calibration_cli(account, data_dir=data_dir)

    def import_external_file(
        self,
        file_path: str,
        data_dir: Path = DEFAULT_DATA_DIR,
    ) -> List[Tuple[str, Path, int, int]]:
        return import_wuwa_file(file_path, data_dir=data_dir)

    def export_external_file(
        self,
        account: AccountData,
        output_path: Path,
    ) -> Path:
        return export_wwgf_file(account, output_path)
