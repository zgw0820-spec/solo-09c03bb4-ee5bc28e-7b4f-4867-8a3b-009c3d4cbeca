"""领域模型（纯数据结构，与接口/存储解耦）。"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass(frozen=True)
class Reason:
    """一条卡点/跳过原因。code 稳定可机读，message 面向值班员。"""
    code: str
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class OsdInfo:
    osd_id: int
    uuid: str
    up: bool
    in_cluster: bool


@dataclass(frozen=True)
class PgInfo:
    pgid: str
    pool_id: int
    up: tuple[int, ...]
    acting: tuple[int, ...]
    state: str


@dataclass(frozen=True)
class PoolInfo:
    pool_id: int
    name: str
    size: int
    min_size: int


@dataclass(frozen=True)
class Layout:
    """同一轮 ceph osd dump + ceph pg dump 中单个三副本池的布局。"""
    pool: PoolInfo
    osds: dict[int, OsdInfo]
    pgs: list[PgInfo]
    osd_epoch: Optional[int]
    pg_epoch: Optional[int]

    def osd_pgs(self, osd_id: int) -> list[PgInfo]:
        return [pg for pg in self.pgs if osd_id in pg.acting]


@dataclass
class SelectionResult:
    """选批结果。selected 为空即无解，blockers 给出卡点。"""
    selected: list[int] = field(default_factory=list)
    floor_pgs: list[str] = field(default_factory=list)
    skipped: dict[int, Reason] = field(default_factory=dict)
    blockers: list[Reason] = field(default_factory=list)

    @property
    def feasible(self) -> bool:
        return bool(self.selected)


@dataclass(frozen=True)
class GateCheck:
    name: str
    ok: bool
    detail: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class GateResult:
    """下一批放行闸门：上一批换盘是否已闭环、新快照是否健康。"""
    passed: bool
    checks: list[GateCheck] = field(default_factory=list)
    previous_request_no: Optional[str] = None

    def failures(self) -> list[GateCheck]:
        return [c for c in self.checks if not c.ok]
