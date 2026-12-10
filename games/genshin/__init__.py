"""原神游戏适配器实现。"""

from pathlib import Path
from typing import Callable, List, Optional, Tuple

from core.adapter import GameAdapter, GameCapabilities
from core.models import AccountData, FetchResult, GachaRecord, PoolConfig
from core.storage import DEFAULT_DATA_DIR, merge_records_by_id
from games.genshin.analyzer import print_account_report
from games.genshin.calibration import load_calibration, run_calibration_cli
from games.genshin.config import (
    DISPLAY_NAME,
    GAME_ID,
    GENSHIN_POOL_CONFIGS,
    VIEW_SCOPES,
)
from games.genshin.fetcher import (
    fetch_all_pools,
    get_latest_ids_by_pool,
    pick_valid_url,
    probe_uid,
)
from games.genshin.importer import export_uigf_file, import_uigf_file
from games.genshin.url_finder import find_gacha_urls_windows, normalize_gacha_url


class GenshinAdapter(GameAdapter):
    game_id = GAME_ID
    display_name = DISPLAY_NAME
    capabilities = GameCapabilities(
        auto_fetch_platforms=("win32",),
        manual_fetch=True,
        stats_analysis=True,
        calibration=True,
        import_external=True,
        export_external=True,
        simulator=True,
    )

    auto_fetch_hint = "请确保已在游戏内打开过一次【祈愿 -> 历史记录】。"
    manual_url_hint = "请粘贴包含 authkey 的 getGachaLog 链接（直接回车取消）> "
    import_format_name = "UIGF JSON"
    import_hint = "支持提瓦特小助手、胡桃工具箱、寻空等工具导出的 UIGF v2/v3/v4 JSON 文件。"
    calibration_menu_desc = "捕获明光 / 武器定轨 / 集录定轨 / 起点水位"
    export_format_name = "UIGF v4.0 JSON"

    def get_pool_configs(self) -> List[PoolConfig]:
        return list(GENSHIN_POOL_CONFIGS)

    def find_urls_local(self, custom_dir: Optional[str] = None) -> List[Tuple[str, str]]:
        return find_gacha_urls_windows(custom_data_dir=custom_dir)

    def normalize_url(self, raw_url: str) -> Optional[str]:
        return normalize_gacha_url(raw_url)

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
        latest_ids = get_latest_ids_by_pool(existing_account) if incremental else {}
        return fetch_all_pools(
            base_url=valid_url,
            latest_ids_by_pool=latest_ids,
            incremental=incremental,
            progress_callback=progress_callback,
        )

    def merge_records(
        self,
        existing: List[GachaRecord],
        incoming: List[GachaRecord],
    ) -> Tuple[List[GachaRecord], int]:
        return merge_records_by_id(existing, incoming)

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
        return import_uigf_file(file_path, data_dir=data_dir)

    def export_external_file(
        self,
        account: AccountData,
        output_path: Path,
    ) -> Path:
        return export_uigf_file(account, output_path)
