"""蓝原游戏适配器（仅启用抽卡模拟能力）。"""

from typing import List

from core.adapter import GameAdapter, GameCapabilities
from core.models import PoolConfig
from games.azur.config import AZUR_POOL_CONFIGS, DISPLAY_NAME, GAME_ID


class AzurAdapter(GameAdapter):
    game_id = GAME_ID
    display_name = DISPLAY_NAME
    capabilities = GameCapabilities(simulator=True)

    def get_pool_configs(self) -> List[PoolConfig]:
        return list(AZUR_POOL_CONFIGS)
