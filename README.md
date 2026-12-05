# Ceph 换盘分批放行 API

机房分批更换 Ceph 三副本池硬盘时的安全放行服务。值班员提交同一轮采集的
`ceph osd dump -f json` 与 `ceph pg dump -f json` 快照、待换盘号、每批盘数上限、
允许降到 `min_size` 的 PG 数，服务按布局约束选批并出具回执；下一批必须等上一批
同号换盘（UUID 变更）并恢复 up/in、全池恢复健康后才放行。

## 安全规则（与需求一一对应）

1. **健康前置**：全池 PG 均为 `active+clean` 且 `up == acting`，承载 OSD 均 up/in，
   且池 `size=3`，否则不选批，回执给出逐条卡点。
2. **min_size 硬约束**：模拟扣掉整批盘后，每个 PG 剩余副本数仍须 `>= min_size`，
   破线的盘跳过并记录 `PG_BELOW_MIN`。
3. **触底上限硬约束**：剩余副本恰好等于 `min_size` 的 PG（触底组）数量不得超过
   申请的 `max_floor_pgs`，超限的盘跳过并记录 `FLOOR_LIMIT`。
4. **批内贪心**：按值班员提交顺序逐盘尝试，安全就加入，直到 `max_batch`；
   整盘选不出即 `REJECTED`，回执 `blockers`/`skipped` 说明每个卡点。
5. **下一批闸门**：同池最近一次 `APPROVED` 的每块盘，必须在新快照中满足
   同号仍在、UUID 已变更、up 且 in；epoch 须推进；新快照全池健康。任一不过即拒绝。
6. **幂等**：同一 `request_no` 重试直接返回 SQLite 中已落库的原回执，不重复选批。

## 目录结构

```
app/
  config.py     运行配置（DB 路径、epoch 校验开关）
  exceptions.py 快照结构异常（-> HTTP 400）
  models.py     领域模型：布局、选批结果、闸门结果
  ceph.py       解析 osd/pg dump JSON（兼容新旧字段命名）
  health.py     全池健康前置校验
  selector.py   选批算法（贪心 + min_size/触底模拟）
  gate.py       下一批闭环闸门
  storage.py    SQLite 放行记录（WAL，申请号唯一）
  service.py    业务编排：幂等 -> 解析 -> 闸门 -> 选批 -> 落库
  api.py        FastAPI 路由（multipart 表单）
  main.py       应用入口（lifespan 建表）
tests/          pytest 22 项（算法/闸门/端到端 API）
tests/fixtures/ 三轮模拟集群快照（健康 / 换盘后 / 不健康）
scripts/
  generate_fixtures.py  生成模拟快照
  demo.sh               端到端演示请求
Dockerfile, docker-compose.yml, requirements.txt
```

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 存活检查 |
| POST | `/approvals` | multipart 表单提交放行申请 |
| GET | `/approvals/{request_no}` | 按申请号取原回执 |

`POST /approvals` 表单字段：

| 字段 | 说明 |
| --- | --- |
| `request_no` | 申请号，重复提交即幂等重试 |
| `pool` | 池名或池 ID（单池三副本） |
| `candidate_osds` | 待换盘号，逗号分隔，如 `0,5` |
| `max_batch` | 每批盘数上限，>=1 |
| `max_floor_pgs` | 允许触底（=min_size）的 PG 数上限，>=0 |
| `osd_dump` | `ceph osd dump -f json` 文件 |
| `pg_dump` | 同一轮 `ceph pg dump -f json` 文件 |

业务拒绝（无可行批次、闸门未过）返回 **HTTP 200 + `status=REJECTED`**，卡点见
`blockers`/`skipped`/`gate.checks`；快照结构问题与参数错误返回 400/422。

## Docker Compose 启动

```bash
docker compose up --build -d
curl -fsS http://127.0.0.1:8000/health
# 交互文档：http://127.0.0.1:8000/docs
```

SQLite 数据存于命名卷 `approval-data`（容器内 `/data/approvals.sqlite3`），
夹具以只读方式挂到容器内 `/fixtures`。

## 本地运行（无 Docker 时）

```bash
python3 -m pip install -r requirements.txt
export APPROVAL_DB_PATH=./data/approvals.sqlite3
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## 走通换盘前后流程的请求

```bash
# 首批：换盘前全池健康，放行 osd.0、osd.5
curl -fsS -X POST http://127.0.0.1:8000/approvals \
  -F "request_no=REQ-001" -F "pool=data" \
  -F "candidate_osds=0,5" -F "max_batch=3" -F "max_floor_pgs=6" \
  -F "osd_dump=@tests/fixtures/round0_healthy.osd.json;type=application/json" \
  -F "pg_dump=@tests/fixtures/round0_healthy.pg.json;type=application/json"

# 同申请号重试 -> 原回执（幂等）
# 换申请号但仍用旧快照 -> REJECTED，gate.checks 显示 UUID 未变/epoch 未推进
# 换盘完成后用 round1_replaced 快照申请 -> 闸门通过，放第二批
# 完整脚本：
BASE=http://127.0.0.1:8000 bash scripts/demo.sh
```

## 测试

```bash
python3 -m pytest tests/          # 22 项：算法、闸门、API 端到端
python3 -I scripts/generate_fixtures.py   # 重新生成模拟快照
```

## 设计说明与边界

- 选批采用保序贪心（值班员提交顺序即优先级），在给定顺序下最大化可放盘数；
  不做全局最优组合搜索，避免给出值班员未预期的盘序。
- “同一轮快照”通过两份 JSON 的 `epoch` 一致性尽力校验（可用 `CHECK_EPOCH=0` 关闭），
  生产中仍应由采集流程保证同源。
- 触底判定以 PG 的 `acting` 集为准（健康前置已保证 up==acting）。
- 仅受理单池三副本；非三副本池直接以 `POOL_NOT_THREE_COPIES` 阻断。
