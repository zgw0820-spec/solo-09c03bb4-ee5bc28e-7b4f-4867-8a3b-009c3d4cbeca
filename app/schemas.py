"""接口出入参模型。"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class ReasonItem(BaseModel):
    code: str
    message: str


class GateCheckItem(BaseModel):
    name: str
    ok: bool
    detail: str


class GateInfo(BaseModel):
    passed: bool
    previous_request_no: Optional[str] = None
    checks: list[GateCheckItem] = Field(default_factory=list)


class ReceiptResponse(BaseModel):
    request_no: str
    pool: str
    status: str  # APPROVED / REJECTED
    max_batch: int
    max_floor_pgs: int
    candidate_osds: list[int]
    selected_osds: list[int]
    floor_pgs: list[str]
    floor_count: int
    skipped: dict[str, ReasonItem]
    blockers: list[ReasonItem]
    gate: GateInfo
    selected_uuids: dict[str, str] = Field(
        default_factory=dict, description="本批各盘换盘前 UUID，供下一批闸门核对同号换盘"
    )
    osd_epoch: Optional[int] = None
    pg_epoch: Optional[int] = None
    message: str


class HealthResponse(BaseModel):
    status: str
    db_path: str
