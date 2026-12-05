"""FastAPI 入口。"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from .api import router
from .config import settings
from . import storage


@asynccontextmanager
async def lifespan(app: FastAPI):
    storage.init_db(settings.db_path)
    yield


app = FastAPI(
    title="Ceph 换盘分批放行 API",
    description="基于同一轮 osd/pg dump 的三副本池安全换盘选批与下一批闸门服务",
    version="1.0.0",
    lifespan=lifespan,
)
app.include_router(router)
