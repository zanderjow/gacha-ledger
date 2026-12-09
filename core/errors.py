"""跨游戏共享的基础异常类型。"""


class UrlFindError(RuntimeError):
    """获取抽卡记录链接失败时抛出的异常。"""


class FetchError(RuntimeError):
    """拉取抽卡记录失败的基础异常。"""


class AuthKeyExpiredError(FetchError):
    """抽卡链接中的鉴权凭证已过期或无效。"""
