"""下一批闸门测试。"""
from __future__ import annotations

from pathlib import Path

from app.ceph import parse_layout
from app.gate import evaluate_gate

FIXTURES = Path(__file__).parent / "fixtures"


def _layout(round_name: str):
    return parse_layout(
        (FIXTURES / f"{round_name}.osd.json").read_bytes(),
        (FIXTURES / f"{round_name}.pg.json").read_bytes(),
        "data",
    )


def test_first_batch_gate_passes():
    gate = evaluate_gate(_layout("round0_healthy"), None, {}, None)
    assert gate.passed
    assert gate.checks[0].name == "FIRST_BATCH"


def test_gate_passes_after_same_id_uuid_replacement_and_health():
    round0 = _layout("round0_healthy")
    old_uuids = {0: round0.osds[0].uuid, 5: round0.osds[5].uuid}
    gate = evaluate_gate(_layout("round1_replaced"), "REQ-001", old_uuids, round0.osd_epoch)
    assert gate.passed
    names = {c.name for c in gate.checks}
    assert {"osd.0", "osd.5", "EPOCH_ADVANCED", "POOL_HEALTHY"} <= names
    assert all(c.ok for c in gate.checks)


def test_gate_fails_when_uuid_unchanged():
    round0 = _layout("round0_healthy")
    # 拿 round0 自己当“新快照”：UUID 没变、epoch 没推进
    gate = evaluate_gate(round0, "REQ-001", {0: round0.osds[0].uuid}, round0.osd_epoch)
    assert not gate.passed
    failed_names = {c.name for c in gate.failures()}
    assert "osd.0" in failed_names
    assert "EPOCH_ADVANCED" in failed_names


def test_gate_fails_on_unhealthy_new_snapshot():
    round0 = _layout("round0_healthy")
    gate = evaluate_gate(
        _layout("round2_unhealthy"),
        "REQ-001",
        {0: round0.osds[0].uuid},
        round0.osd_epoch,
    )
    assert not gate.passed
    health_check = next(c for c in gate.checks if c.name == "POOL_HEALTHY")
    assert not health_check.ok
