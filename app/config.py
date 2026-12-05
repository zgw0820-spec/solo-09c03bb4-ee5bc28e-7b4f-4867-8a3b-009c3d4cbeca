"""运行配置。"""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Settings:
    db_path: str = os.getenv("APPROVAL_DB_PATH", "/data/approvals.sqlite3")
    # 仅用于“同一轮快照”的最佳努力校验；生产中仍以调用方提交同轮输出为准
    check_epoch: bool = os.getenv("CHECK_EPOCH", "1") == "1"


settings = Settings()
