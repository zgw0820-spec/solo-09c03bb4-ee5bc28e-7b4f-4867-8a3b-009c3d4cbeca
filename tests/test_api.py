"""端到端 API 测试：覆盖换盘前申请、幂等重试、下一批闸门、健康拦截。"""
from __future__ import annotations


def _form(request_no: str, candidates: str, max_batch: int = 3, max_floor: int = 4) -> dict:
    return {
        "request_no": request_no,
        "pool": "data",
        "candidate_osds": candidates,
        "max_batch": str(max_batch),
        "max_floor_pgs": str(max_floor),
    }

def _post(client, round_files, request_no, candidates, **kw):
    files = {
        "osd_dump": ("osd.json", round_files["osd_dump"], "application/json"),
        "pg_dump": ("pg.json", round_files["pg_dump"], "application/json"),
    }
    return client.post("/approvals", data=_form(request_no, candidates, **kw), files=files)


def test_health_endpoint(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_full_disk_replacement_workflow(client, upload_pair):
    # ---- 换盘前：首批申请，首次无闸门。0 与 5 不共用任何 PG ----
    resp = _post(client, upload_pair("round0_healthy"), "REQ-001", "0,5", max_floor=6)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "APPROVED"
    assert body["selected_osds"] == [0, 5]
    # 0 承载 1.0/1.1，5 承载 1.2/1.4/1.5，扣盘后这 5 个 PG 均触底（剩 2 副本）
    assert body["floor_count"] == 5
    assert set(body["floor_pgs"]) == {"1.0", "1.1", "1.2", "1.4", "1.5"}
    assert body["gate"]["passed"] is True
    # 回执携带换盘前 UUID，供下一批闸门核对
    assert set(body["selected_uuids"]) == {"0", "5"}
    assert all(len(v) == 36 for v in body["selected_uuids"].values())

    # ---- 同申请号重试：返回原回执（幂等）----
    retry = _post(client, upload_pair("round0_healthy"), "REQ-001", "0,5", max_floor=6)
    assert retry.status_code == 200
    assert retry.json() == body

    # 也可用 GET 取原回执
    got = client.get("/approvals/REQ-001")
    assert got.status_code == 200
    assert got.json()["request_no"] == "REQ-001"

    # ---- 新申请号但快照没更新：闸门拦截（UUID 未换、epoch 未推进）----
    blocked = _post(client, upload_pair("round0_healthy"), "REQ-002", "2,4")
    assert blocked.status_code == 200
    blocked_body = blocked.json()
    assert blocked_body["status"] == "REJECTED"
    assert blocked_body["selected_osds"] == []
    assert blocked_body["gate"]["passed"] is False
    gate_codes = " ".join(c["detail"] for c in blocked_body["gate"]["checks"])
    assert "UUID 未变化" in gate_codes

    # ---- 0/5 同号换 UUID + 恢复 up/in + 全池健康的新快照：闸门通过并放第二批 ----
    resp2 = _post(client, upload_pair("round1_replaced"), "REQ-003", "2,3,4", max_floor=6)
    assert resp2.status_code == 200, resp2.text
    body2 = resp2.json()
    assert body2["status"] == "APPROVED"
    assert body2["gate"]["passed"] is True
    assert body2["gate"]["previous_request_no"] == "REQ-001"
    # round1 新布局：1.3=[3,5,6]，2 与 3 不共用 PG；4 与 3 共用 1.3 -> 再加会破线
    assert body2["selected_osds"] == [2, 3]
    assert body2["skipped"]["4"]["code"] == "PG_BELOW_MIN"


def test_unhealthy_snapshot_rejects(client, upload_pair):
    # 先放一批，再用不健康快照申请下一批
    _post(client, upload_pair("round0_healthy"), "REQ-100", "0,1,3")
    resp = _post(client, upload_pair("round2_unhealthy"), "REQ-101", "2,7")
    assert resp.json()["status"] == "REJECTED"
    assert resp.json()["gate"]["passed"] is False


def test_bad_candidate_format_returns_400(client, upload_pair):
    files = {
        "osd_dump": ("osd.json", upload_pair("round0_healthy")["osd_dump"], "application/json"),
        "pg_dump": ("pg.json", upload_pair("round0_healthy")["pg_dump"], "application/json"),
    }
    data = _form("REQ-BAD", "0,x")
    resp = client.post("/approvals", data=data, files=files)
    assert resp.status_code == 400


def test_missing_pool_returns_400(client, fixtures_dir):
    files = {
        "osd_dump": ("osd.json", (fixtures_dir / "round0_healthy.osd.json").read_bytes(), "application/json"),
        "pg_dump": ("pg.json", (fixtures_dir / "round0_healthy.pg.json").read_bytes(), "application/json"),
    }
    data = _form("REQ-NP", "0")
    data["pool"] = "ghost-pool"
    resp = client.post("/approvals", data=data, files=files)
    assert resp.status_code == 400
    assert "找不到池" in resp.json()["detail"]


def test_invalid_json_returns_400(client):
    files = {
        "osd_dump": ("osd.json", b"{not-json", "application/json"),
        "pg_dump": ("pg.json", b"{}", "application/json"),
    }
    resp = client.post("/approvals", data=_form("REQ-JSON", "0"), files=files)
    assert resp.status_code == 400
    assert "JSON" in resp.json()["detail"]


def test_get_unknown_request_404(client):
    assert client.get("/approvals/NOPE").status_code == 404


def test_invalid_params_return_422(client, upload_pair):
    files = {
        "osd_dump": ("osd.json", upload_pair("round0_healthy")["osd_dump"], "application/json"),
        "pg_dump": ("pg.json", upload_pair("round0_healthy")["pg_dump"], "application/json"),
    }
    bad = _form("REQ-422", "0", max_batch=0)
    assert client.post("/approvals", data=bad, files=files).status_code == 422
    bad = _form("REQ-422", "0", max_batch=1)
    bad["max_floor_pgs"] = "-1"
    assert client.post("/approvals", data=bad, files=files).status_code == 422
