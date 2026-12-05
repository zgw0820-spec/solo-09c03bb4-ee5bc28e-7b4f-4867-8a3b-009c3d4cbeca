"""全池健康前置校验：所有 PG active+clean 且 up==acting，承载 OSD 均 up/in。"""
from __future__ import annotations

from .models import Layout, Reason

ACTIVE_CLEAN = "active+clean"


def validate_health(layout: Layout) -> list[Reason]:
    """返回卡点列表；空列表表示全池满足选批前置条件。"""
    reasons: list[Reason] = []
    pool = layout.pool

    if pool.size != 3:
        reasons.append(
            Reason("POOL_NOT_THREE_COPIES", f"池 {pool.name} 的 size={pool.size}，本服务仅受理三副本池")
        )
    if not (1 <= pool.min_size <= pool.size):
        reasons.append(
            Reason("INVALID_MIN_SIZE", f"池 {pool.name} 的 min_size={pool.min_size} 不在 1..size 范围内")
        )

    for pg in layout.pgs:
        if pg.state != ACTIVE_CLEAN:
            reasons.append(
                Reason("PG_NOT_CLEAN", f"PG {pg.pgid} 状态为 {pg.state}，要求全部为 {ACTIVE_CLEAN}")
            )
        if pg.up != pg.acting:
            reasons.append(
                Reason(
                    "UP_ACTING_MISMATCH",
                    f"PG {pg.pgid} up={list(pg.up)} 与 acting={list(pg.acting)} 不一致",
                )
            )
        if len(pg.acting) != pool.size:
            reasons.append(
                Reason(
                    "PG_SIZE_MISMATCH",
                    f"PG {pg.pgid} acting 副本数 {len(pg.acting)} 不等于池 size={pool.size}",
                )
            )
        if len(set(pg.acting)) != len(pg.acting):
            reasons.append(Reason("PG_DUPLICATE_OSD", f"PG {pg.pgid} acting 中存在重复 OSD：{list(pg.acting)}"))
        for osd_id in pg.acting:
            osd = layout.osds.get(osd_id)
            if osd is None:
                reasons.append(Reason("OSD_UNKNOWN", f"PG {pg.pgid} 引用了 osd dump 中不存在的 osd.{osd_id}"))
                continue
            if not osd.up:
                reasons.append(Reason("OSD_DOWN", f"osd.{osd_id} 处于 down，PG {pg.pgid} 无法安全扣盘"))
            if not osd.in_cluster:
                reasons.append(Reason("OSD_OUT", f"osd.{osd_id} 处于 out，PG {pg.pgid} 无法安全扣盘"))
    return reasons
