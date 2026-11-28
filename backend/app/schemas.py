"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None


class InspectionBatchPayload(BaseModel):
    """批量送检：值班员多选已到期船，一次送给同一检修班组。"""
    vessel_ids: list[int] = Field(default_factory=list)
    repair_crew_id: int
    window_start: str
    window_end: str
    operator: str | None = "值班员"
    # 可选：逐船覆盖派工窗口（外泊船可给出不同窗口），不传则整批共用一个窗口。
    per_vessel_windows: dict[str, dict[str, str]] = Field(default_factory=dict)


class DispatchDecisionPayload(BaseModel):
    reason: str | None = None


class DetainPayload(BaseModel):
    reason: str
    emergency_item: str | None = None


class EmergencyItemPayload(BaseModel):
    item_name: str
