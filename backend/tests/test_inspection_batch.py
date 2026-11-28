"""批量送检领域测试。

验收主线（与业务需求一一对应）：
1. 值班员多选三艘已到期船一次送检，逐船取得分船占用单据和派工申请；
2. 同一班组同一时段只能确认一份派工，冲突申请无法确认；
3. 第一艘船开工后按原工作单完工，已拆检工作不能改判滞留；
4. 第二艘船滞留并追加紧急项目，到期项目与未派工作量保留；
5. 没排上的船不删除任何到期项目；
6. 船舶登记受理派用请求时，未开工与拆检中项目严格区分、不混状态。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.maintenance import (
    DISPATCH_CONFIRMED,
    DISPATCH_PENDING,
    OCC_DETAINED,
    OCC_FINISHED,
    OCC_SCHEDULED,
    OCC_UNSCHEDULED,
    OCC_WORKING,
    WORK_DISASSEMBLED,
    WORK_FINISHED,
    WORK_PENDING,
    MaintenanceService,
)

client = TestClient(app)

CREW_ID = 1
WINDOW = {"start": "2026-12-01", "end": "2026-12-05"}


@pytest.fixture(autouse=True)
def reset_domain_tables():
    """内存仓库是模块级单例，每个用例前重置批量送检相关表，避免串状态。"""
    from app.seed import SEED_ROWS
    from app.store import store

    for table in ("maintenance", "inspection_batch", "vessel_occupancy", "dispatch_request"):
        store.rows(table)[:] = [dict(row) for row in SEED_ROWS[table]]
    yield


@pytest.fixture()
def batch_payload() -> dict:
    return {
        "vessel_ids": [1, 2, 3],
        "repair_crew_id": CREW_ID,
        "window_start": WINDOW["start"],
        "window_end": WINDOW["end"],
        "operator": "值班员甲",
    }


def _create_batch(payload: dict) -> dict:
    resp = client.post("/api/maintenance/inspection-batches", json=payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"]
    return body["data"]


def test_due_vessels_lists_three_vessels_with_workload():
    """入口：值班员能多选的只能是有到期项目的船，逐船带未派工作量。"""
    resp = client.get("/api/maintenance/due-vessels")
    assert resp.status_code == 200
    items = resp.json()["items"]
    by_vessel = {row["vessel_id"]: row for row in items}
    assert set(by_vessel) == {1, 2, 3}
    for vessel_id in (1, 2, 3):
        assert by_vessel[vessel_id]["due_count"] >= 1
        # 初始所有到期项目均未派工，未派工作量等于到期项目数
        assert by_vessel[vessel_id]["undispatched_count"] == by_vessel[vessel_id]["due_count"]
        assert all(item["work_state"] == WORK_PENDING for item in by_vessel[vessel_id]["due_items"])


def test_batch_creates_per_vessel_occupancy_and_requests(batch_payload):
    """多选三艘船送检：每船一份分船占用单据 + 一份派工申请。"""
    data = _create_batch(batch_payload)
    batch = data["batch"]
    assert batch["vessel_ids"] == [1, 2, 3]
    assert len(data["occupancies"]) == 3
    assert len(data["dispatch_requests"]) == 3

    occ_by_vessel = {occ["vessel_id"]: occ for occ in data["occupancies"]}
    for vessel_id in (1, 2, 3):
        occ = occ_by_vessel[vessel_id]
        assert occ["repair_crew_id"] == CREW_ID
        assert occ["申请窗口开始"] == WINDOW["start"]
        # 每份分船占用单据都带着该船的到期项目清单，未排上也不丢
        assert len(occ["maintenance_ids"]) >= 1

    reqs = data["dispatch_requests"]
    assert [r["排队序号"] for r in reqs] == [1, 2, 3]


def test_crew_occupied_only_once_for_same_window(batch_payload):
    """同一班组同一时段只能确认一份派工：第一艘排上，其余时间冲突。"""
    data = _create_batch(batch_payload)
    reqs = sorted(data["dispatch_requests"], key=lambda r: r["排队序号"])
    first, second, third = reqs

    # 第一份申请在创建时即确认，班组被占一次
    assert first["status"] == DISPATCH_CONFIRMED
    assert second["status"] == DISPATCH_PENDING
    assert third["status"] == DISPATCH_PENDING
    assert second["冲突说明"] and "同一时段只能确认一份派工" in second["冲突说明"]
    assert third["冲突说明"]

    occ_by_vessel = {occ["vessel_id"]: occ for occ in data["occupancies"]}
    assert occ_by_vessel[1]["status"] == OCC_SCHEDULED
    assert occ_by_vessel[1]["实际窗口开始"] == WINDOW["start"]
    assert occ_by_vessel[2]["status"] == OCC_UNSCHEDULED
    assert occ_by_vessel[3]["status"] == OCC_UNSCHEDULED

    # 班组侧确认第二份冲突申请必须被拒绝（HTTP 409）
    resp = client.post(f"/api/maintenance/dispatch-requests/{second['id']}/confirm")
    assert resp.status_code == 409
    assert "同一时段只能确认一份派工" in resp.json()["detail"]

    # 汇总口径：班组在该窗口只被占用一次
    assert data["summary"]["crew_occupied_once"] is True
    assert data["summary"] == {"selected": 3, "scheduled": 1, "unscheduled": 2, "crew_occupied_once": True}


def test_unscheduled_vessel_keeps_due_items_and_workload(batch_payload):
    """没排上的船：到期项目一条不删，工作单仍是未开工，未派工作量保留。"""
    data = _create_batch(batch_payload)
    occ_3 = next(occ for occ in data["occupancies"] if occ["vessel_id"] == 3)
    assert occ_3["status"] == OCC_UNSCHEDULED
    assert occ_3["未派工作量"] == len(occ_3["maintenance_ids"])

    svc = MaintenanceService()
    due_map = {row["vessel_id"]: row for row in svc.due_vessels()}
    assert due_map[3]["due_count"] == len(occ_3["maintenance_ids"])
    for item in due_map[3]["due_items"]:
        assert item["work_state"] == WORK_PENDING


def test_first_vessel_starts_and_finishes_on_original_work_orders(batch_payload):
    """先标第一艘开工，再按原工作单逐张完工；已开工船不能改判滞留。"""
    data = _create_batch(batch_payload)
    occ_1 = next(occ for occ in data["occupancies"] if occ["vessel_id"] == 1)

    resp = client.post(f"/api/maintenance/occupancies/{occ_1['id']}/start")
    assert resp.status_code == 200
    assert resp.json()["entry"]["status"] == OCC_WORKING

    # 占用单据下的未开工工作单全部转为拆检中
    detail = client.get(f"/api/maintenance/inspection-batches/{data['batch']['id']}").json()
    occ_1_view = next(occ for occ in detail["occupancies"] if occ["vessel_id"] == 1)
    assert all(wo["work_state"] == WORK_DISASSEMBLED for wo in occ_1_view["work_orders"])

    # 已开工船申请滞留必须被拒绝：继续按原工作单完工
    resp = client.post(
        f"/api/maintenance/occupancies/{occ_1['id']}/detain",
        json={"reason": "外泊未归"},
    )
    assert resp.status_code == 400
    assert "已经开始检修" in resp.json()["detail"]

    # 拆检中的工作单逐张完工
    for mid in occ_1["maintenance_ids"]:
        resp = client.post(f"/api/maintenance/work-orders/{mid}/complete")
        assert resp.status_code == 200
        assert client.get(f"/api/maintenance/{mid}").json()["工作单状态"] == WORK_FINISHED

    # 全部工作单完工后，分船占用单据自动完工
    detail = client.get(f"/api/maintenance/inspection-batches/{data['batch']['id']}").json()
    occ_1_view = next(occ for occ in detail["occupancies"] if occ["vessel_id"] == 1)
    assert occ_1_view["status"] == OCC_FINISHED
    assert occ_1_view["未派工作量"] == 0


def test_second_vessel_detained_with_emergency_item(batch_payload):
    """第二艘船滞留并增加一条紧急项目：未派工作量增加，项目保持未开工。"""
    data = _create_batch(batch_payload)
    occ_2 = next(occ for occ in data["occupancies"] if occ["vessel_id"] == 2)
    original_count = len(occ_2["maintenance_ids"])

    resp = client.post(
        f"/api/maintenance/occupancies/{occ_2['id']}/detain",
        json={"reason": "外泊武汉锚地，风浪太大暂时到不了", "emergency_item": "主机滑油管泄漏抢修"},
    )
    assert resp.status_code == 200
    entry = resp.json()["entry"]
    assert entry["status"] == OCC_DETAINED
    assert entry["滞留原因"] == "外泊武汉锚地，风浪太大暂时到不了"

    detail = client.get(f"/api/maintenance/inspection-batches/{data['batch']['id']}").json()
    occ_2_view = next(occ for occ in detail["occupancies"] if occ["vessel_id"] == 2)
    assert len(occ_2_view["maintenance_ids"]) == original_count + 1
    assert len(occ_2_view["紧急项目"]) == 1
    # 紧急项目是未开工工作单，未派工作量同步增加
    assert occ_2_view["未派工作量"] == original_count + 1
    assert occ_2_view["work_orders"][-1]["work_state"] == WORK_PENDING
    assert occ_2_view["work_orders"][-1]["item"] == "主机滑油管泄漏抢修"

    # 滞留船不能直接开工
    resp = client.post(f"/api/maintenance/occupancies/{occ_2['id']}/start")
    assert resp.status_code == 400
    assert "滞留" in resp.json()["detail"]


def test_vessel_dispatch_check_separates_work_states(batch_payload):
    """船舶登记受理派用请求：按分船占用单据核对窗口，未开工/拆检中不混状态。"""
    data = _create_batch(batch_payload)
    detail = data
    occ_1 = next(occ for occ in detail["occupancies"] if occ["vessel_id"] == 1)
    occ_2 = next(occ for occ in detail["occupancies"] if occ["vessel_id"] == 2)

    # 船1开工（拆检中），船2滞留追加紧急项目（未开工）
    client.post(f"/api/maintenance/occupancies/{occ_1['id']}/start")
    client.post(
        f"/api/maintenance/occupancies/{occ_2['id']}/detain",
        json={"reason": "外泊到不了", "emergency_item": "应急舵系复查"},
    )

    # 船1：有实际派工窗口，未完成项目全部落在拆检中，未开工为空
    check_1 = client.get("/api/maintenance/vessel/1/dispatch-check").json()
    assert check_1["found"]
    assert check_1["dispatch_window"]["start"] == WINDOW["start"]
    assert check_1["dispatch_window"]["occupancy_status"] == OCC_WORKING
    assert len(check_1["unfinished"]["拆检中"]) >= 1
    assert check_1["unfinished"]["未开工"] == []

    # 船2：滞留中，窗口未成立；紧急项目与原到期项目都在未开工，不与拆检混淆
    check_2 = client.get("/api/maintenance/vessel/2/dispatch-check").json()
    assert check_2["dispatch_window"] is None
    assert check_2["can_accept"] is False
    assert any("滞留" in reason for reason in check_2["reasons"])
    not_started_names = [item["item"] for item in check_2["unfinished"]["未开工"]]
    assert "应急舵系复查" in not_started_names
    assert check_2["unfinished"]["拆检中"] == []

    # 船3：未排上，到期项目保留在未开工，受理结论为不可受理
    check_3 = client.get("/api/maintenance/vessel/3/dispatch-check").json()
    assert check_3["dispatch_window"] is None
    assert any("未排上" in reason for reason in check_3["reasons"])
    assert len(check_3["unfinished"]["未开工"]) >= 1
    assert check_3["unfinished"]["拆检中"] == []


def test_confirm_conflicting_request_after_window_freed(batch_payload):
    """窗口让出后（改到不重叠窗口），冲突申请可以确认，班组仍只占一次。"""
    data = _create_batch(batch_payload)
    reqs = {r["vessel_id"]: r for r in data["dispatch_requests"]}
    second = reqs[2]

    # 原窗口冲突，确认失败
    assert client.post(f"/api/maintenance/dispatch-requests/{second['id']}/confirm").status_code == 409

    # 班组改用不重叠的新窗口重新发起船2的送检批次
    later_payload = {
        "vessel_ids": [2],
        "repair_crew_id": CREW_ID,
        "window_start": "2026-12-08",
        "window_end": "2026-12-10",
    }
    later = _create_batch(later_payload)
    later_req = later["dispatch_requests"][0]
    resp = client.post(f"/api/maintenance/dispatch-requests/{later_req['id']}/confirm")
    assert resp.status_code == 200
    assert resp.json()["entry"]["status"] == DISPATCH_CONFIRMED

    # 同一班组两份已确认派工，但窗口互不重叠，不构成同时段重复占用
    assert later["summary"]["crew_occupied_once"] is True


def test_batch_rejects_non_due_vessel(batch_payload):
    """非到期船不能进入批量送检入口。"""
    # 新建一艘没有任何维保项目的船
    resp = client.post("/api/vessel", json={"values": {"船名": "无维保船", "船舶类型": "客船", "载重吨位": "100吨"}})
    new_id = resp.json()["entry"]["id"]
    payload = dict(batch_payload)
    payload["vessel_ids"] = [new_id]
    resp = client.post("/api/maintenance/inspection-batches", json=payload)
    assert resp.status_code == 400
    assert "已到期" in resp.json()["detail"]


def test_repair_crews_endpoint():
    resp = client.get("/api/maintenance/repair-crews")
    assert resp.status_code == 200
    crews = resp.json()["items"]
    assert len(crews) == 2
    assert all("班组名称" in crew for crew in crews)


def test_created_work_order_always_pending():
    """通用登记入口创建的维保工作单一律未开工，忽略外部传入的状态。"""
    resp = client.post("/api/maintenance", json={
        "values": {
            "维保项目": "锚机年检",
            "维保周期": "12个月",
            "vessel_id": 1,
            "工作单状态": "已完工",
        }
    })
    assert resp.status_code == 200
    entry = resp.json()["entry"]
    assert entry["工作单状态"] == WORK_PENDING
