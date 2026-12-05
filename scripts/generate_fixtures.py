"""生成演示与测试用的 Ceph dump 夹具（非真实集群数据）。

布局（池 data，size=3, min_size=2，8 块 OSD，6 个 PG）：
  1.0 = [0,1,2]   1.1 = [0,3,4]   1.2 = [1,3,5]
  1.3 = [2,4,6]   1.4 = [1,5,7]   1.5 = [2,5,6]

round0_healthy   全池 active+clean，up==acting
round1_replaced  0/5 同号换 UUID 并恢复 up/in，epoch 推进，重新平衡后全池健康
round2_unhealthy 1.2 降级为 active+degraded+undersized 且 up!=acting（闸门应拦截）
"""
from __future__ import annotations

import json
import os
import uuid

PG_LAYOUT = {
    "1.0": [0, 1, 2],
    "1.1": [0, 3, 4],
    "1.2": [1, 3, 5],
    "1.3": [2, 4, 6],
    "1.4": [1, 5, 7],
    "1.5": [2, 5, 6],
}


def _osd_dump(uuids: dict[int, str], epoch: int, down: set[int] | None = None) -> dict:
    down = down or set()
    return {
        "epoch": epoch,
        "osds": [
            {
                "osd": osd_id,
                "uuid": uuids[osd_id],
                "up": 0 if osd_id in down else 1,
                "down": 1 if osd_id in down else 0,
                "in": 1,
                "out": 0,
            }
            for osd_id in sorted(uuids)
        ],
        "pools": [
            {
                "pool": 1,
                "pool_name": "data",
                "size": 3,
                "min_size": 2,
                "crush_rule": 1,
            }
        ],
    }


def _pg_dump(overrides: dict[str, dict], epoch: int) -> dict:
    stats = []
    for pgid, acting in PG_LAYOUT.items():
        override = overrides.get(pgid, {})
        acting = override.get("acting", acting)
        up = override.get("up", list(acting))
        state = override.get("state", "active+clean")
        stats.append(
            {
                "pgid": pgid,
                "state": state,
                "up_primary": up[0],
                "acting_primary": acting[0],
                "up": up,
                "acting": acting,
            }
        )
    return {"epoch": epoch, "pg_stats": stats}


def main() -> None:
    out_dir = os.path.join(os.path.dirname(__file__), "..", "tests", "fixtures")
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)

    base_uuids = {i: str(uuid.uuid4()) for i in range(8)}

    rounds = {
        "round0_healthy": {
            "epoch": 7,
            "uuids": dict(base_uuids),
            "down": set(),
            "pg_overrides": {},
        },
        "round1_replaced": {
            "epoch": 12,
            # osd.0 / osd.5 同号换盘：ID 不变、UUID 全部换新
            "uuids": {**base_uuids, 0: str(uuid.uuid4()), 5: str(uuid.uuid4())},
            "down": set(),
            "pg_overrides": {
                # 重新平衡后的新布局（仍是三副本、全 clean）
                "1.0": {"acting": [0, 1, 2]},
                "1.1": {"acting": [0, 3, 4]},
                "1.2": {"acting": [3, 5, 6]},
                "1.3": {"acting": [2, 4, 6]},
                "1.4": {"acting": [1, 5, 7]},
                "1.5": {"acting": [2, 5, 7]},
            },
        },
        "round2_unhealthy": {
            "epoch": 13,
            "uuids": {
                **{i: str(uuid.uuid4()) for i in range(8)},
            },
            "down": {3},
            "pg_overrides": {
                "1.2": {
                    "state": "active+degraded+undersized",
                    "acting": [1, 5],
                    "up": [1, 3, 5],
                }
            },
        },
    }

    for name, spec in rounds.items():
        osd_dump = _osd_dump(spec["uuids"], spec["epoch"], spec["down"])
        pg_dump = _pg_dump(spec["pg_overrides"], spec["epoch"])
        with open(os.path.join(out_dir, f"{name}.osd.json"), "w", encoding="utf-8") as f:
            json.dump(osd_dump, f, ensure_ascii=False, indent=2)
        with open(os.path.join(out_dir, f"{name}.pg.json"), "w", encoding="utf-8") as f:
            json.dump(pg_dump, f, ensure_ascii=False, indent=2)
        print(f"wrote {name}: {len(osd_dump['osds'])} osds, {len(pg_dump['pg_stats'])} pgs")


if __name__ == "__main__":
    main()
