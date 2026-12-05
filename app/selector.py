"""分批选盘算法。

规则（三副本池）：
1. 全池 PG 均为 active+clean 且 up==acting 才允许选批（health 前置）；
2. 扣掉整批盘后，每个 PG 剩余副本数仍须 >= min_size（硬约束）；
3. 剩余副本数恰好等于 min_size 的“触底组”数量不得超过申请上限（硬约束）；
4. 在上述约束与每批盘数上限内，按值班员提交顺序贪心逐盘加入；
5. 无法加入的盘逐盘给出卡点；整盘选不出即无解。
"""
from __future__ import annotations

from .health import validate_health
from .models import Layout, Reason, SelectionResult


def _remaining(pg_acting: tuple[int, ...], removed: set[int]) -> int:
    return sum(1 for osd_id in pg_acting if osd_id not in removed)


def evaluate_addition(layout: Layout, selected: list[int], osd_id: int, max_floor_pgs: int) -> Reason | None:
    """模拟把 osd_id 加入已选批次，返回卡点；None 表示可安全加入。"""
    trial = set(selected) | {osd_id}
    floor_count = 0
    min_size = layout.pool.min_size
    for pg in layout.pgs:
        remain = _remaining(pg.acting, trial)
        if remain < min_size:
            return Reason(
                "PG_BELOW_MIN",
                f"加入 osd.{osd_id} 后 PG {pg.pgid} 仅剩 {remain} 副本，低于 min_size={min_size}",
            )
        if remain == min_size:
            floor_count += 1
    if floor_count > max_floor_pgs:
        return Reason(
            "FLOOR_LIMIT",
            f"加入 osd.{osd_id} 后触底 PG 将达 {floor_count} 个，超过上限 {max_floor_pgs}",
        )
    return None


def select_batch(layout: Layout, candidates: list[int], max_batch: int, max_floor_pgs: int) -> SelectionResult:
    result = SelectionResult()

    health_issues = validate_health(layout)
    if health_issues:
        result.blockers.extend(health_issues)
        return result

    # 去重保序
    unique_candidates: list[int] = list(dict.fromkeys(candidates))

    # 未知盘号属于申请错误，硬阻断整次选批
    unknown = [osd_id for osd_id in unique_candidates if osd_id not in layout.osds]
    if unknown:
        result.blockers.append(Reason("OSD_UNKNOWN", f"osd dump 中不存在的盘号：{sorted(unknown)}"))
        return result

    participating = {osd_id for pg in layout.pgs for osd_id in pg.acting}
    selected: list[int] = []

    for osd_id in unique_candidates:
        if len(selected) >= max_batch:
            result.skipped[osd_id] = Reason("BATCH_FULL", f"已达每批盘数上限 {max_batch}，本盘留待后续批次")
            continue
        if osd_id not in participating:
            result.skipped[osd_id] = Reason("NOT_IN_POOL", f"osd.{osd_id} 不承载目标池任何 PG，无需纳入换盘批次")
            continue
        blocker = evaluate_addition(layout, selected, osd_id, max_floor_pgs)
        if blocker is not None:
            result.skipped[osd_id] = blocker
            continue
        selected.append(osd_id)

    result.selected = selected
    removed = set(selected)
    result.floor_pgs = sorted(
        pg.pgid for pg in layout.pgs if _remaining(pg.acting, removed) == layout.pool.min_size
    )

    if not selected:
        result.blockers.append(
            Reason(
                "NO_FEASIBLE_BATCH",
                "没有任何候选盘可在满足 min_size 与触底上限的前提下成批："
                + "；".join(f"osd.{osd_id}: {r.code}" for osd_id, r in result.skipped.items()),
            )
        )
    return result
