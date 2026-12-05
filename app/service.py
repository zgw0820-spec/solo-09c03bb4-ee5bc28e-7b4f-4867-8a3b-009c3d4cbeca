"""放行业务编排：幂等 -> 快照解析 -> 下一批闸门 -> 选批 -> 回执落库。"""
from __future__ import annotations

import sqlite3
from typing import Any, Optional

from .ceph import parse_layout
from .config import settings
from .gate import evaluate_gate
from .models import Reason
from .selector import select_batch
from . import storage


def _reason_dict(reasons: list[Reason]) -> list[dict[str, Any]]:
    return [r.to_dict() for r in reasons]


def _gate_to_dict(gate) -> dict[str, Any]:
    return {
        "passed": gate.passed,
        "previous_request_no": gate.previous_request_no,
        "checks": [c.to_dict() for c in gate.checks],
    }


def submit_approval(
    request_no: str,
    pool: str,
    candidate_osds: list[int],
    max_batch: int,
    max_floor_pgs: int,
    osd_dump_raw: bytes,
    pg_dump_raw: bytes,
    db_path: Optional[str] = None,
) -> dict[str, Any]:
    db_path = db_path or settings.db_path
    storage.init_db(db_path)

    # 幂等：同一申请号重试，原样返回已落库回执
    existing = storage.get_receipt(request_no, db_path)
    if existing is not None:
        return existing

    # 结构校验由 parse_layout 抛 SnapshotError -> 路由层转 400
    layout = parse_layout(osd_dump_raw, pg_dump_raw, pool, check_epoch=settings.check_epoch)

    # 下一批闸门：上一批是否已同号换 UUID 恢复 up/in，新快照是否全池健康
    previous = storage.latest_approved(pool, db_path)
    if previous is None:
        previous_osds: dict[int, str] = {}
        previous_request_no: Optional[str] = None
        previous_epoch: Optional[int] = None
    else:
        previous_osds = {int(k): v for k, v in previous["selected_uuids"].items()}
        previous_request_no = previous["request_no"]
        previous_epoch = previous.get("osd_epoch")

    gate = evaluate_gate(layout, previous_request_no, previous_osds, previous_epoch)

    selection = select_batch(layout, candidate_osds, max_batch, max_floor_pgs)

    gate_passed = gate.passed
    # 闸门未过时，安全起见不允许任何盘进入本批
    if not gate_passed:
        gate_blockers = [
            Reason("GATE_BLOCKED", f"[{c.name}] {c.detail}") for c in gate.failures()
        ]
        blockers = gate_blockers + selection.blockers
        selected: list[int] = []
        floor_pgs: list[str] = []
    else:
        blockers = selection.blockers
        selected = selection.selected
        floor_pgs = selection.floor_pgs

    status = "APPROVED" if gate_passed and selection.feasible else "REJECTED"
    if status == "APPROVED":
        message = f"放行 {len(selected)} 块盘：{selected}；触底 PG {len(floor_pgs)} 个：{floor_pgs}"
    elif not gate_passed:
        message = "上一批换盘未闭环或新快照未恢复健康，本批不予放行，详见 gate.checks 与 blockers"
    else:
        message = "无可行批次，详见 blockers 与 skipped 的卡点说明"

    receipt = {
        "request_no": request_no,
        "pool": pool,
        "status": status,
        "max_batch": max_batch,
        "max_floor_pgs": max_floor_pgs,
        "candidate_osds": candidate_osds,
        "selected_osds": selected,
        "floor_pgs": floor_pgs,
        "floor_count": len(floor_pgs),
        "skipped": {str(k): v.to_dict() for k, v in selection.skipped.items()},
        "blockers": _reason_dict(blockers),
        "gate": _gate_to_dict(gate),
        "osd_epoch": layout.osd_epoch,
        "pg_epoch": layout.pg_epoch,
        "message": message,
        # 闸门闭环所需：本批各盘换盘前的 UUID
        "selected_uuids": {str(osd_id): layout.osds[osd_id].uuid for osd_id in selected},
    }
    try:
        storage.save_receipt(request_no, pool, status, receipt, db_path)
    except sqlite3.IntegrityError:
        # 并发情况下另一请求已用同申请号落库：以库中原回执为准
        existing = storage.get_receipt(request_no, db_path)
        if existing is not None:
            return existing
        raise
    return receipt
