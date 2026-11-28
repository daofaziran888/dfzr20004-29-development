"""船舶维保「批量送检」路由。

路由层只做参数接收与结果包装，全部状态流转和冲突判断都在
MaintenanceService 内完成，遵守「状态流转只允许在 services 里改」的约定。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.schemas import (
    DetainPayload,
    DispatchDecisionPayload,
    EmergencyItemPayload,
    InspectionBatchPayload,
)
from app.services.maintenance import MaintenanceService
from app.services.vessel import VesselService

router = APIRouter(prefix="/api/maintenance", tags=["船舶维保-批量送检"])


def _service() -> MaintenanceService:
    return MaintenanceService()


@router.get("/due-vessels")
def due_vessels():
    """可批量送检的到期船：逐船到期项目与未派工作量。"""
    return {"items": _service().due_vessels()}


@router.get("/repair-crews")
def repair_crews():
    """检修班组清单，供批量送检选择承接班组。"""
    from app.store import store

    return {"items": list(store.rows("repair_crew"))}


@router.post("/inspection-batches")
def create_inspection_batch(payload: InspectionBatchPayload):
    """多选已到期船发起批量送检，逐船生成分船占用单据和派工申请。"""
    per_vessel = {
        int(vessel_id): window for vessel_id, window in payload.per_vessel_windows.items()
    }
    detail, error = _service().create_inspection_batch(
        payload.vessel_ids,
        payload.repair_crew_id,
        payload.window_start,
        payload.window_end,
        operator=payload.operator or "值班员",
        per_vessel_windows=per_vessel,
    )
    if detail is None:
        raise HTTPException(status_code=400, detail=error)
    return {"ok": True, "message": "批量送检已受理，逐船占用单据与派工申请已生成", "data": detail}


@router.get("/inspection-batches")
def list_inspection_batches():
    return {"items": _service().list_inspection_batches()}


@router.get("/inspection-batches/{batch_id}")
def get_inspection_batch(batch_id: int):
    detail = _service().get_inspection_batch(batch_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"批量送检单 {batch_id} 不存在")
    return detail


@router.get("/dispatch-requests")
def list_dispatch_requests(repair_crew_id: int | None = None):
    """班组侧的派工申请清单（可按班组过滤），含时间冲突说明。"""
    return {"items": _service().list_dispatch_requests(repair_crew_id)}


@router.post("/dispatch-requests/{request_id}/confirm")
def confirm_dispatch(request_id: int):
    """班组确认派工：同一时段一个班组只能确认一份，冲突时返回 409。"""
    entry, message = _service().confirm_dispatch(request_id)
    if entry is None:
        raise HTTPException(status_code=409, detail=message)
    return {"ok": True, "message": message, "entry": entry}


@router.post("/dispatch-requests/{request_id}/reject")
def reject_dispatch(request_id: int, payload: DispatchDecisionPayload):
    entry, message = _service().reject_dispatch(request_id, payload.reason or "")
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "entry": entry}


@router.post("/occupancies/{occupancy_id}/start")
def start_vessel_work(occupancy_id: int):
    """标记一艘船开工：占用单据进检修中，未开工工作单转拆检中。"""
    entry, message = _service().start_vessel_work(occupancy_id)
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "entry": entry}


@router.post("/occupancies/{occupancy_id}/detain")
def detain_vessel(occupancy_id: int, payload: DetainPayload):
    """外泊到不了等原因滞留，可同时追加一条紧急项目。"""
    entry, message = _service().detain_vessel(
        occupancy_id, payload.reason, emergency_item=payload.emergency_item or ""
    )
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "entry": entry}


@router.post("/occupancies/{occupancy_id}/emergency-item")
def add_emergency_item(occupancy_id: int, payload: EmergencyItemPayload):
    """滞留船增加一条紧急维保项目（未开工工作单，计入未派工作量）。"""
    entry, message = _service().add_emergency_item(occupancy_id, payload.item_name)
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": f"紧急项目「{payload.item_name}」已追加", "entry": entry}


@router.post("/work-orders/{maintenance_id}/complete")
def complete_work_order(maintenance_id: int):
    """已拆检的工作单按原工作单完工。"""
    entry, message = _service().complete_work_order(maintenance_id)
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "entry": entry}


@router.get("/vessel/{vessel_id}/dispatch-check")
def vessel_dispatch_check(vessel_id: int):
    """船舶登记受理派用请求：按分船占用单据核对窗口与未完成项目状态。"""
    return VesselService().dispatch_check(vessel_id)
