#!/usr/bin/env bash
# 端到端演示：用夹具快照走通“换盘前放行 -> 幂等重试 -> 闸门锁 -> 同号换盘后下一批”。
# 用法：
#   BASE=http://127.0.0.1:8000 scripts/demo.sh
set -euo pipefail

BASE="${BASE:-http://127.0.0.1:8000}"
FIX="${FIX_DIR:-tests/fixtures}"
j() { python3 -m json.tool; }

echo "== 0. 健康检查 =="
curl -fsS "$BASE/health" | j

echo
echo "== 1. 首批放行（换盘前，round0 全池 active+clean） =="
curl -fsS -X POST "$BASE/approvals" \
  -F "request_no=REQ-DEMO-001" \
  -F "pool=data" \
  -F "candidate_osds=0,5" \
  -F "max_batch=3" \
  -F "max_floor_pgs=6" \
  -F "osd_dump=@$FIX/round0_healthy.osd.json;type=application/json" \
  -F "pg_dump=@$FIX/round0_healthy.pg.json;type=application/json" | j

echo
echo "== 2. 同一申请号重试 -> 原回执（幂等，可与步骤 1 逐字段比对） =="
curl -fsS -X POST "$BASE/approvals" \
  -F "request_no=REQ-DEMO-001" \
  -F "pool=data" \
  -F "candidate_osds=0,5" \
  -F "max_batch=3" \
  -F "max_floor_pgs=6" \
  -F "osd_dump=@$FIX/round0_healthy.osd.json;type=application/json" \
  -F "pg_dump=@$FIX/round0_healthy.pg.json;type=application/json" | j

echo
echo "== 3. 新批次但仍提交旧快照 -> 闸门拦截（UUID 未变、epoch 未推进） =="
curl -fsS -X POST "$BASE/approvals" \
  -F "request_no=REQ-DEMO-002" \
  -F "pool=data" \
  -F "candidate_osds=2,3" \
  -F "max_batch=3" \
  -F "max_floor_pgs=6" \
  -F "osd_dump=@$FIX/round0_healthy.osd.json;type=application/json" \
  -F "pg_dump=@$FIX/round0_healthy.pg.json;type=application/json" | j

echo
echo "== 4. 提交换盘后快照（0/5 同号换 UUID、恢复 up/in、全池健康）-> 放第二批 =="
curl -fsS -X POST "$BASE/approvals" \
  -F "request_no=REQ-DEMO-003" \
  -F "pool=data" \
  -F "candidate_osds=2,3,4" \
  -F "max_batch=3" \
  -F "max_floor_pgs=6" \
  -F "osd_dump=@$FIX/round1_replaced.osd.json;type=application/json" \
  -F "pg_dump=@$FIX/round1_replaced.pg.json;type=application/json" | j

echo
echo "== 5. 用不健康快照申请 -> 闸门拒绝（PG 非 clean / up!=acting / OSD down） =="
curl -fsS -X POST "$BASE/approvals" \
  -F "request_no=REQ-DEMO-004" \
  -F "pool=data" \
  -F "candidate_osds=2,7" \
  -F "max_batch=3" \
  -F "max_floor_pgs=6" \
  -F "osd_dump=@$FIX/round2_unhealthy.osd.json;type=application/json" \
  -F "pg_dump=@$FIX/round2_unhealthy.pg.json;type=application/json" | j

echo
echo "== 6. 按申请号查询历史回执 =="
curl -fsS "$BASE/approvals/REQ-DEMO-001" | j
