/**
 * 船舶维保「批量送检」前端接口封装。
 * 与后端 /api/maintenance/* 路由一一对应，页面只消费这里的类型化方法。
 */
import { request } from './client'

export type WorkState = '未开工' | '拆检中' | '已完工'
export type OccupancyStatus = '已排期' | '检修中' | '已完工' | '滞留' | '未排上'
export type DispatchStatus = '待确认' | '已确认' | '已驳回'

export type DueVessel = {
  vessel_id: number
  vessel_name: string
  due_count: number
  undispatched_count: number
  due_items: {
    maintenance_id: number
    item: string
    due_date: string
    work_state: WorkState
  }[]
}

export type RepairCrew = {
  id: number
  班组名称: string
  班组工种: string
  当班人数: string
  负责人: string
}

export type WorkOrderView = {
  maintenance_id: number
  item: string
  work_state: WorkState
}

export type OccupancyView = {
  id: number
  status: OccupancyStatus
  batch_id: number
  vessel_id: number
  vessel_name: string
  repair_crew_id: number
  repair_crew_name: string
  申请窗口开始: string
  申请窗口结束: string
  实际窗口开始: string | null
  实际窗口结束: string | null
  到期项目数: number
  未派工作量: number
  maintenance_ids: number[]
  滞留原因: string | null
  紧急项目: { maintenance_id: number; item: string }[]
  备注说明: string
  work_orders: WorkOrderView[]
}

export type DispatchRequestRow = {
  id: number
  status: DispatchStatus
  batch_id: number
  occupancy_id: number
  vessel_id: number
  vessel_name: string
  repair_crew_id: number
  repair_crew_name: string
  window_start: string
  window_end: string
  冲突说明: string | null
  排队序号: number
  abnormal: boolean
}

export type BatchDetail = {
  batch: {
    id: number
    批次编号: string
    status: string
    repair_crew_id: number
    repair_crew_name: string
    window_start: string
    window_end: string
    发起人: string
    vessel_ids: number[]
    scheduled_vessel_ids: number[]
    unscheduled_vessel_ids: number[]
  }
  occupancies: OccupancyView[]
  dispatch_requests: DispatchRequestRow[]
  summary: {
    selected: number
    scheduled: number
    unscheduled: number
    crew_occupied_once: boolean
  }
}

export type DispatchCheck = {
  found: boolean
  vessel_id: number
  vessel_name: string
  dispatch_window: {
    occupancy_id: number
    start: string
    end: string
    crew: string
    occupancy_status: OccupancyStatus
  } | null
  occupancies: {
    occupancy_id: number
    batch_id: number
    status: OccupancyStatus
    申请窗口: [string, string]
    实际窗口: [string | null, string | null]
    未派工作量: number
    滞留原因: string | null
  }[]
  unfinished: {
    未开工: { maintenance_id: number; item: string; due_date: string }[]
    拆检中: { maintenance_id: number; item: string; due_date: string }[]
  }
  finished_count: number
  can_accept: boolean
  reasons: string[]
}

async function unwrap<T>(response: Response): Promise<T> {
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new Error(body.detail ?? `接口返回 ${response.status}`)
  }
  return body as T
}

export async function fetchDueVessels(): Promise<DueVessel[]> {
  return unwrap<{ items: DueVessel[] }>(await request('/api/maintenance/due-vessels')).then((b) => b.items)
}

export async function fetchRepairCrews(): Promise<RepairCrew[]> {
  return unwrap<{ items: RepairCrew[] }>(await request('/api/maintenance/repair-crews')).then((b) => b.items)
}

export async function createInspectionBatch(payload: {
  vessel_ids: number[]
  repair_crew_id: number
  window_start: string
  window_end: string
  operator?: string
}): Promise<{ ok: boolean; message: string; data: BatchDetail }> {
  return unwrap(
    await request('/api/maintenance/inspection-batches', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  )
}

export async function fetchBatch(batchId: number): Promise<BatchDetail> {
  return unwrap(await request(`/api/maintenance/inspection-batches/${batchId}`))
}

export async function fetchDispatchRequests(crewId?: number): Promise<DispatchRequestRow[]> {
  const query = crewId ? `?repair_crew_id=${crewId}` : ''
  return unwrap<{ items: DispatchRequestRow[] }>(
    await request(`/api/maintenance/dispatch-requests${query}`),
  ).then((b) => b.items)
}

export async function confirmDispatch(requestId: number): Promise<{ ok: boolean; message: string }> {
  return unwrap(
    await request(`/api/maintenance/dispatch-requests/${requestId}/confirm`, { method: 'POST' }),
  )
}

export async function startVesselWork(occupancyId: number): Promise<{ ok: boolean; message: string }> {
  return unwrap(await request(`/api/maintenance/occupancies/${occupancyId}/start`, { method: 'POST' }))
}

export async function detainVessel(
  occupancyId: number,
  reason: string,
  emergencyItem: string,
): Promise<{ ok: boolean; message: string }> {
  return unwrap(
    await request(`/api/maintenance/occupancies/${occupancyId}/detain`, {
      method: 'POST',
      body: JSON.stringify({ reason, emergency_item: emergencyItem || null }),
    }),
  )
}

export async function addEmergencyItem(
  occupancyId: number,
  itemName: string,
): Promise<{ ok: boolean; message: string }> {
  return unwrap(
    await request(`/api/maintenance/occupancies/${occupancyId}/emergency-item`, {
      method: 'POST',
      body: JSON.stringify({ item_name: itemName }),
    }),
  )
}

export async function completeWorkOrder(maintenanceId: number): Promise<{ ok: boolean; message: string }> {
  return unwrap(
    await request(`/api/maintenance/work-orders/${maintenanceId}/complete`, { method: 'POST' }),
  )
}

export async function fetchDispatchCheck(vesselId: number): Promise<DispatchCheck> {
  return unwrap(await request(`/api/maintenance/vessel/${vesselId}/dispatch-check`))
}
