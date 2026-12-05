"""领域异常：输入/快照结构问题 -> 400；业务安全拦截不抛异常，落库为 REJECTED。"""


class SnapshotError(ValueError):
    """快照 JSON 缺失、无法解析或结构不符合约定。"""
