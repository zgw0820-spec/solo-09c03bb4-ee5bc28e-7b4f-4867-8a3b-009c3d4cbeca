"""下一批闸门：上一批每块盘必须同号换 UUID 并恢复 up/in，且新快照全池健康。"""
from __future__ import annotations

from typing import Optional

from .health import validate_health
from .models import GateCheck, GateResult, Layout


def evaluate_gate(
    new_layout: Layout,
    previous_request_no: Optional[str],
    previous_osds: dict[int, str],
    previous_epoch: Optional[int],
) -> GateResult:
    """previous_osds: {osd_id: 换盘前 uuid}。为空表示首次申请，直接通过。"""
    checks: list[GateCheck] = []

    if not previous_osds:
        checks.append(GateCheck("FIRST_BATCH", True, "首次申请，无上一批待闭环换盘"))
        return GateResult(passed=True, checks=checks, previous_request_no=None)

    result = GateResult(passed=True, checks=checks, previous_request_no=previous_request_no)

    for osd_id, old_uuid in sorted(previous_osds.items()):
        osd = new_layout.osds.get(osd_id)
        if osd is None:
            result.passed = False
            checks.append(GateCheck(f"osd.{osd_id}", False, f"新快照中找不到 osd.{osd_id}（要求同号换盘）"))
            continue
        if osd.uuid == old_uuid:
            result.passed = False
            checks.append(GateCheck(f"osd.{osd_id}", False, f"osd.{osd_id} UUID 未变化，疑似尚未换盘"))
        else:
            checks.append(GateCheck(f"osd.{osd_id}", True, f"UUID 已更新：{old_uuid[:8]}… -> {osd.uuid[:8]}…"))
        if not (osd.up and osd.in_cluster):
            result.passed = False
            checks.append(GateCheck(f"osd.{osd_id}", False, f"osd.{osd_id} 未恢复 up/in（up={osd.up}, in={osd.in_cluster}）"))
        else:
            checks.append(GateCheck(f"osd.{osd_id}", True, "已恢复 up 且 in"))

    if previous_epoch is not None and new_layout.osd_epoch is not None:
        advanced = int(new_layout.osd_epoch) > int(previous_epoch)
        if not advanced:
            result.passed = False
            checks.append(
                GateCheck("EPOCH_ADVANCED", False,
                          f"osd map epoch 未推进（{previous_epoch} -> {new_layout.osd_epoch}），快照可能未更新")
            )
        else:
            checks.append(GateCheck("EPOCH_ADVANCED", True, f"osd map epoch {previous_epoch} -> {new_layout.osd_epoch}"))

    health_issues = validate_health(new_layout)
    if health_issues:
        result.passed = False
        checks.append(
            GateCheck(
                "POOL_HEALTHY",
                False,
                "新快照未恢复全池健康：" + "；".join(f"[{r.code}] {r.message}" for r in health_issues),
            )
        )
    else:
        checks.append(GateCheck("POOL_HEALTHY", True, "全池 PG active+clean 且 up==acting，承载 OSD 均 up/in"))

    return result
