"""选批算法单元测试（不经过 HTTP/SQLite）。

夹具布局（min_size=2，扣任一承载盘都会让相关 PG 由 3 副本降为 2 副本=触底）：
  1.0=[0,1,2] 1.1=[0,3,4] 1.2=[1,3,5] 1.3=[2,4,6] 1.4=[1,5,7] 1.5=[2,5,6]
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.ceph import parse_layout
from app.models import Reason
from app.selector import evaluate_addition, select_batch

FIXTURES = Path(__file__).parent / "fixtures"


def _layout(round_name: str = "round0_healthy"):
    return parse_layout(
        (FIXTURES / f"{round_name}.osd.json").read_bytes(),
        (FIXTURES / f"{round_name}.pg.json").read_bytes(),
        "data",
    )


def test_healthy_layout_passes_precheck():
    layout = _layout()
    result = select_batch(layout, [0], max_batch=3, max_floor_pgs=2)
    assert result.feasible
    assert result.selected == [0]
    # osd.0 承载 1.0、1.1，扣掉后两个 PG 各剩 2 副本，恰好触底（min_size=2）
    assert set(result.floor_pgs) == {"1.0", "1.1"}


def test_greedy_skips_conflicting_and_floor_limited_disks():
    layout = _layout()
    result = select_batch(layout, [0, 7, 1, 6], max_batch=3, max_floor_pgs=4)
    # 0 -> 触底 1.0/1.1；7 与 0 无共用 PG，加入后触底组=1.0/1.1/1.4（3 个）
    assert result.selected == [0, 7]
    # 1 与 0 共用 1.0：再加会让 1.0 只剩 1 副本 -> 跌破 min_size
    assert result.skipped[1].code == "PG_BELOW_MIN"
    # 6 加入后累计触底组将达 5 个，超过上限 4
    assert result.skipped[6].code == "FLOOR_LIMIT"


def test_floor_limit_blocks_addition():
    layout = _layout()
    result = select_batch(layout, [0, 6], max_batch=3, max_floor_pgs=3)
    # 0 已产生 2 个触底组；6 会再让 1.3、1.5 触底，累计 4 > 3
    assert result.selected == [0]
    assert result.skipped[6].code == "FLOOR_LIMIT"


def test_batch_size_cap_is_enforced():
    layout = _layout()
    result = select_batch(layout, [0, 7, 6], max_batch=1, max_floor_pgs=6)
    assert result.selected == [0]
    assert result.skipped[7].code == "BATCH_FULL"
    assert result.skipped[6].code == "BATCH_FULL"


def test_unknown_osd_is_hard_blocker():
    layout = _layout()
    result = select_batch(layout, [9], max_batch=2, max_floor_pgs=6)
    assert not result.feasible
    assert result.blockers[0].code == "OSD_UNKNOWN"


def test_no_feasible_batch_explains_blocker():
    layout = _layout()
    # max_floor=0：osd.2 承载三个 PG，扣掉即触底，floor 上限 0 -> 无解
    result = select_batch(layout, [2], max_batch=3, max_floor_pgs=0)
    assert not result.feasible
    assert result.blockers[-1].code == "NO_FEASIBLE_BATCH"
    assert result.skipped[2].code == "FLOOR_LIMIT"


def test_duplicate_candidates_are_deduped_preserving_order():
    layout = _layout()
    result = select_batch(layout, [0, 0, 7], max_batch=3, max_floor_pgs=4)
    assert result.selected == [0, 7]


def test_unhealthy_layout_blocks_selection():
    layout = _layout("round2_unhealthy")
    result = select_batch(layout, [0], max_batch=3, max_floor_pgs=6)
    codes = {r.code for r in result.blockers}
    assert "PG_NOT_CLEAN" in codes
    assert "UP_ACTING_MISMATCH" in codes
    assert "OSD_DOWN" in codes
    assert not result.feasible


def test_evaluate_addition_directly():
    layout = _layout()
    # min_size=2：同一 PG 扣两块盘必破线（1.0 同时含 0 和 1）
    reason = evaluate_addition(layout, [0], 1, max_floor_pgs=10)
    assert isinstance(reason, Reason)
    assert reason.code == "PG_BELOW_MIN"
    # 0 与 7 不共用任何 PG
    assert evaluate_addition(layout, [0], 7, max_floor_pgs=10) is None


def test_epoch_mismatch_rejected():
    with pytest.raises(ValueError, match="epoch"):
        parse_layout(
            (FIXTURES / "round0_healthy.osd.json").read_bytes(),
            (FIXTURES / "round1_replaced.pg.json").read_bytes(),
            "data",
        )


def test_osd_outside_pool_is_skipped(tmp_path):
    # 构造一个 osd dump 含 osd.9，但所有 PG 都不承载它
    import json

    osd_dump = json.loads((FIXTURES / "round0_healthy.osd.json").read_text())
    osd_dump["osds"].append({"osd": 9, "uuid": "00000000-0000-0000-0000-000000000009",
                             "up": 1, "down": 0, "in": 1, "out": 0})
    pg_dump = (FIXTURES / "round0_healthy.pg.json").read_text()
    layout = parse_layout(json.dumps(osd_dump), pg_dump, "data")

    result = select_batch(layout, [9, 0], max_batch=3, max_floor_pgs=6)
    assert result.selected == [0]
    assert result.skipped[9].code == "NOT_IN_POOL"
