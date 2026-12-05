"""FastAPI 路由。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from .config import settings
from .exceptions import SnapshotError
from .schemas import HealthResponse, ReceiptResponse
from .service import submit_approval
from . import storage

router = APIRouter()


def _parse_candidates(raw: str) -> list[int]:
    try:
        return [int(part.strip()) for part in raw.split(",") if part.strip()]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="candidate_osds 必须是逗号分隔的整数盘号，例如 0,3,5") from exc


@router.get("/health", response_model=HealthResponse, tags=["运维"])
def health() -> HealthResponse:
    return HealthResponse(status="ok", db_path=settings.db_path)


@router.post("/approvals", response_model=ReceiptResponse, tags=["换盘放行"])
async def create_approval(
    request_no: str = Form(..., description="申请号，同一申请号重试返回同一份回执"),
    pool: str = Form(..., description="池名或池 ID，本服务仅受理单池三副本"),
    candidate_osds: str = Form(..., description="待换盘号，逗号分隔，如 0,3,5"),
    max_batch: int = Form(..., ge=1, description="每批盘数上限"),
    max_floor_pgs: int = Form(..., ge=0, description="允许降到 min_size 的 PG 数上限"),
    osd_dump: UploadFile = File(..., description="`ceph osd dump -f json` 输出"),
    pg_dump: UploadFile = File(..., description="同一轮 `ceph pg dump -f json` 输出"),
) -> ReceiptResponse:
    candidates = _parse_candidates(candidate_osds)
    if not candidates:
        raise HTTPException(status_code=400, detail="candidate_osds 至少包含一个盘号")

    osd_raw = await osd_dump.read()
    pg_raw = await pg_dump.read()
    try:
        receipt = submit_approval(
            request_no=request_no,
            pool=pool,
            candidate_osds=candidates,
            max_batch=max_batch,
            max_floor_pgs=max_floor_pgs,
            osd_dump_raw=osd_raw,
            pg_dump_raw=pg_raw,
        )
    except SnapshotError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ReceiptResponse(**receipt)


@router.get("/approvals/{request_no}", response_model=ReceiptResponse, tags=["换盘放行"])
def get_approval(request_no: str) -> ReceiptResponse:
    receipt = storage.get_receipt(request_no)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"申请号 {request_no} 无放行记录")
    return ReceiptResponse(**receipt)
