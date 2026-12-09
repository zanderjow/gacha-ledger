"""内置游戏适配器注册入口。"""

from core.adapter import register_adapter
from games.azur import AzurAdapter
from games.genshin import GenshinAdapter
from games.wuwa import WuwaAdapter


def register_builtin_games() -> None:
    """幂等注册所有内置游戏适配器。"""
    register_adapter(GenshinAdapter())
    register_adapter(WuwaAdapter())
    register_adapter(AzurAdapter())


register_builtin_games()
