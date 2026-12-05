"""解析同一轮 `ceph osd dump -f json` 与 `ceph pg dump -f json` 输出。

只读取本服务需要的字段，兼容新旧两版字段命名：
- osd dump: osds[].osd/osd_id, uuid, up/down, in/out（旧版为 up/in 的 1/0）
- pg dump: pg_stats[].pgid/pgid_leaf, state（字符串或数组）, up_primary+up/up_ondisk,
           acting_primary+acting/acting_ondisk
"""
from __future__ import annotations

import json
from typing import Any, Optional

from .exceptions import SnapshotError
from .models import Layout, OsdInfo, PgInfo, PoolInfo


def _load_json(raw: bytes | str | None, label: str) -> Any:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise SnapshotError(f"{label} 为空，请上传 ceph 命令的 JSON 输出")
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise SnapshotError(f"{label} 不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise SnapshotError(f"{label} 顶层应为 JSON 对象")
    return data


def _as_int(value: Any, path: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise SnapshotError(f"{path} 无法解析为整数：{value!r}") from exc


def _flag(entry: dict, modern: str, legacy: str) -> bool:
    """新版 up/down、in/out 为 1/0；旧版 up、in 为 1/0。"""
    if modern in entry:
        return int(entry[modern]) == 1
    if legacy in entry:
        return int(entry[legacy]) == 1
    raise SnapshotError(f"osd 条目缺少 {modern}/{legacy} 标志：{entry}")


def _parse_osds(osd_dump: dict) -> dict[int, OsdInfo]:
    entries = osd_dump.get("osds")
    if not isinstance(entries, list) or not entries:
        raise SnapshotError("osd dump 中 osds 数组缺失或为空")
    osds: dict[int, OsdInfo] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise SnapshotError("osd dump 的 osds 元素应为对象")
        osd_id = _as_int(entry.get("osd", entry.get("osd_id")), "osds[].osd")
        uuid = str(entry.get("uuid", ""))
        if not uuid:
            raise SnapshotError(f"osd.{osd_id} 缺少 uuid")
        info = OsdInfo(
            osd_id=osd_id,
            uuid=uuid,
            up=_flag(entry, "up", "up"),
            in_cluster=_flag(entry, "in", "in"),
        )
        if osd_id in osds:
            raise SnapshotError(f"osd dump 中 osd.{osd_id} 重复")
        osds[osd_id] = info
    return osds


def _parse_pools(osd_dump: dict) -> list[PoolInfo]:
    entries = osd_dump.get("pools")
    if not isinstance(entries, list) or not entries:
        raise SnapshotError("osd dump 中 pools 数组缺失或为空")
    pools: list[PoolInfo] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise SnapshotError("osd dump 的 pools 元素应为对象")
        pool_id = _as_int(entry.get("pool"), "pools[].pool")
        name = str(entry.get("pool_name", f"pool-{pool_id}"))
        size = _as_int(entry.get("size"), f"pool {name}.size")
        min_size = _as_int(entry.get("min_size"), f"pool {name}.min_size")
        pools.append(PoolInfo(pool_id=pool_id, name=name, size=size, min_size=min_size))
    return pools


def _select_pool(pools: list[PoolInfo], pool_ref: str) -> PoolInfo:
    for pool in pools:
        if pool.name == pool_ref or str(pool.pool_id) == pool_ref:
            return pool
    names = ", ".join(f"{p.name}(id={p.pool_id})" for p in pools)
    raise SnapshotError(f"osd dump 中找不到池 {pool_ref!r}；现有池：{names}")


def _parse_pg_state(raw_state: Any) -> str:
    if isinstance(raw_state, str):
        return raw_state
    if isinstance(raw_state, list) and raw_state:
        return "+".join(str(item) for item in raw_state)
    raise SnapshotError(f"PG state 字段无法识别：{raw_state!r}")


def _pg_pool_id(pgid: str) -> int:
    if "." not in pgid:
        raise SnapshotError(f"PG id 格式应为 <pool>.<ps>：{pgid!r}")
    return _as_int(pgid.split(".", 1)[0], f"pgid {pgid} 的 pool 段")


def _osd_tuple(entry: dict, modern: str, legacy: str, pgid: str) -> tuple[int, ...]:
    raw = entry.get(modern, entry.get(legacy))
    if not isinstance(raw, list):
        raise SnapshotError(f"PG {pgid} 缺少 {modern}/{legacy} 数组")
    return tuple(_as_int(v, f"{pgid}.{modern}") for v in raw)


def _parse_pgs(pg_dump: dict, pool_id: int) -> list[PgInfo]:
    entries = pg_dump.get("pg_stats")
    if entries is None:
        entries = pg_dump.get("pg_info")  # 极旧版本
    if not isinstance(entries, list) or not entries:
        raise SnapshotError("pg dump 中 pg_stats 数组缺失或为空")
    pgs: list[PgInfo] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise SnapshotError("pg_stats 元素应为对象")
        pgid = str(entry.get("pgid", entry.get("pgid_leaf", "")))
        if not pgid:
            raise SnapshotError("PG 条目缺少 pgid")
        if _pg_pool_id(pgid) != pool_id:
            continue  # 只取目标三副本池的 PG
        up = _osd_tuple(entry, "up", "up_ondisk", pgid)
        acting = _osd_tuple(entry, "acting", "acting_ondisk", pgid)
        pgs.append(
            PgInfo(
                pgid=pgid,
                pool_id=pool_id,
                up=up,
                acting=acting,
                state=_parse_pg_state(entry.get("state")),
            )
        )
    if not pgs:
        raise SnapshotError(f"pg dump 中没有属于池 id={pool_id} 的 PG")
    return pgs


def parse_layout(
    osd_dump_raw: bytes | str,
    pg_dump_raw: bytes | str,
    pool_ref: str,
    check_epoch: bool = True,
) -> Layout:
    """从两份 JSON 构造目标池布局，并做结构级校验。"""
    osd_dump = _load_json(osd_dump_raw, "osd dump")
    pg_dump = _load_json(pg_dump_raw, "pg dump")

    osds = _parse_osds(osd_dump)
    pool = _select_pool(_parse_pools(osd_dump), pool_ref)
    pgs = _parse_pgs(pg_dump, pool.pool_id)

    osd_epoch = osd_dump.get("epoch")
    pg_epoch = pg_dump.get("epoch")
    if check_epoch and osd_epoch is not None and pg_epoch is not None and int(osd_epoch) != int(pg_epoch):
        raise SnapshotError(
            f"两份快照 epoch 不一致（osd dump={osd_epoch}, pg dump={pg_epoch}），"
            "请提交同一轮采集的输出"
        )

    return Layout(
        pool=pool,
        osds=osds,
        pgs=pgs,
        osd_epoch=osd_epoch,
        pg_epoch=pg_epoch,
    )
