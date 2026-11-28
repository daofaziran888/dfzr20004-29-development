<template>
  <section class="inspection-panel" data-testid="inspection-panel">
    <header class="panel-head">
      <div>
        <h3>批量送检</h3>
        <p class="page-desc">
          值班员多选已到期船一次送给同一检修班组，逐船生成分船占用单据；同一班组同一时段只能确认一份派工。
        </p>
      </div>
      <button class="btn" type="button" data-testid="refresh-inspection" @click="reloadAll">刷新数据</button>
    </header>

    <p v-if="errorMessage" class="error-text" data-testid="inspection-error">{{ errorMessage }}</p>
    <p v-if="successMessage" class="success-text" data-testid="inspection-success">{{ successMessage }}</p>

    <!-- 第一步：多选到期船送检 -->
    <article class="panel-card" data-testid="due-vessel-card">
      <h4>① 选择已到期船舶（逐船到期项目与未派工作量）</h4>
      <table class="data-table">
        <thead>
          <tr>
            <th>选择</th>
            <th>船舶</th>
            <th>到期项目数</th>
            <th>未派工作量</th>
            <th>到期项目明细（工作单状态）</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="vessel in dueVessels" :key="vessel.vessel_id" :data-testid="`due-row-${vessel.vessel_id}`">
            <td>
              <input
                v-model="selectedVesselIds"
                type="checkbox"
                :value="vessel.vessel_id"
                :data-testid="`select-vessel-${vessel.vessel_id}`"
              />
            </td>
            <td>{{ vessel.vessel_name }}（#{{ vessel.vessel_id }}）</td>
            <td>{{ vessel.due_count }}</td>
            <td :data-testid="`undispatched-${vessel.vessel_id}`">{{ vessel.undispatched_count }}</td>
            <td>
              <span v-for="item in vessel.due_items" :key="item.maintenance_id" class="item-chip" :data-state="item.work_state">
                {{ item.item }}（{{ item.due_date }} · {{ item.work_state }}）
              </span>
            </td>
          </tr>
          <tr v-if="!dueVessels.length">
            <td colspan="5" class="empty-state">当前没有已到期且未完工的船舶</td>
          </tr>
        </tbody>
      </table>

      <form class="dispatch-form" @submit.prevent="submitBatch">
        <label class="create-field">
          <span>检修班组</span>
          <select v-model="form.repair_crew_id" data-testid="crew-select" required>
            <option value="" disabled>请选择班组</option>
            <option v-for="crew in repairCrews" :key="crew.id" :value="crew.id">
              {{ crew.班组名称 }}｜{{ crew.班组工种 }}
            </option>
          </select>
        </label>
        <label class="create-field">
          <span>派工窗口开始</span>
          <input v-model="form.window_start" type="date" data-testid="window-start" required />
        </label>
        <label class="create-field">
          <span>派工窗口结束</span>
          <input v-model="form.window_end" type="date" data-testid="window-end" required />
        </label>
        <button class="btn primary" type="submit" data-testid="submit-batch" :disabled="submitting || !selectedVesselIds.length">
          {{ submitting ? '提交中…' : `批量送检（已选 ${selectedVesselIds.length} 艘）` }}
        </button>
      </form>
    </article>

    <!-- 第二步：派工申请（班组侧，冲突可见） -->
    <article class="panel-card" data-testid="dispatch-card">
      <h4>② 班组派工申请（同一时段仅可确认一份）</h4>
      <table class="data-table">
        <thead>
          <tr>
            <th>排队</th><th>船舶</th><th>班组</th><th>申请窗口</th><th>状态</th><th>冲突说明</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="req in dispatchRequests" :key="req.id" :data-testid="`dispatch-row-${req.id}`" :data-status="req.status">
            <td>{{ req.排队序号 }}</td>
            <td>{{ req.vessel_name }}</td>
            <td>{{ req.repair_crew_name }}</td>
            <td>{{ req.window_start }} ~ {{ req.window_end }}</td>
            <td>
              <span class="status-badge" :data-status="req.status">{{ req.status }}</span>
            </td>
            <td class="conflict-cell">{{ req.冲突说明 ?? '—' }}</td>
            <td class="row-actions">
              <button
                v-if="req.status === '待确认'"
                class="link"
                type="button"
                :data-testid="`confirm-dispatch-${req.id}`"
                @click="onConfirmDispatch(req.id)"
              >
                确认派工
              </button>
              <span v-else class="muted-text">无可执行操作</span>
            </td>
          </tr>
          <tr v-if="!dispatchRequests.length">
            <td colspan="7" class="empty-state">暂无派工申请，请先发起批量送检</td>
          </tr>
        </tbody>
      </table>
    </article>

    <!-- 第三步：逐船派工与分船占用单据 -->
    <article class="panel-card" data-testid="occupancy-card">
      <h4>③ 逐船派工与分船占用单据（含未排上工作与滞留/紧急项目）</h4>
      <div v-for="occ in occupancies" :key="occ.id" class="occupancy-box" :data-testid="`occupancy-${occ.id}`" :data-status="occ.status">
        <div class="occupancy-head">
          <strong>{{ occ.vessel_name }}（#{{ occ.vessel_id }}）</strong>
          <span class="status-badge" :data-status="occ.status">{{ occ.status }}</span>
          <span class="muted-text">班组：{{ occ.repair_crew_name }}</span>
          <span class="muted-text">申请窗口：{{ occ.申请窗口开始 }} ~ {{ occ.申请窗口结束 }}</span>
          <span class="muted-text">
            实际窗口：{{ occ.实际窗口开始 ?? '未成立' }} {{ occ.实际窗口结束 ? '~ ' + occ.实际窗口结束 : '' }}
          </span>
          <span class="muted-text" :data-testid="`occ-workload-${occ.id}`">未派工作量：{{ occ.未派工作量 }}</span>
        </div>

        <table class="data-table inner-table">
          <thead>
            <tr><th>工作单</th><th>项目</th><th>项目状态</th><th>完工操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="wo in occ.work_orders" :key="wo.maintenance_id" :data-testid="`workorder-${wo.maintenance_id}`">
              <td>#{{ wo.maintenance_id }}</td>
              <td>{{ wo.item }}</td>
              <td><span class="status-badge" :data-status="wo.work_state">{{ wo.work_state }}</span></td>
              <td>
                <button
                  v-if="wo.work_state === '拆检中'"
                  class="link"
                  type="button"
                  :data-testid="`complete-wo-${wo.maintenance_id}`"
                  @click="onCompleteWorkOrder(wo.maintenance_id)"
                >
                  按原工作单完工
                </button>
                <span v-else class="muted-text">—</span>
              </td>
            </tr>
          </tbody>
        </table>

        <p v-if="occ.滞留原因" class="detain-reason" data-testid="detain-reason">滞留原因：{{ occ.滞留原因 }}</p>
        <p v-if="occ.紧急项目.length" class="emergency-line">
          紧急项目：
          <span v-for="em in occ.紧急项目" :key="em.maintenance_id" class="item-chip emergency">{{ em.item }}</span>
        </p>

        <div class="occupancy-actions">
          <button
            class="btn"
            type="button"
            :disabled="occ.status === '未排上' || occ.status === '滞留' || occ.status === '检修中' || occ.status === '已完工'"
            :data-testid="`start-${occ.id}`"
            @click="onStart(occ.id)"
          >
            标记开工
          </button>
          <button
            class="btn"
            type="button"
            :disabled="occ.status === '检修中' || occ.status === '已完工'"
            :data-testid="`open-detain-${occ.id}`"
            @click="openDetain(occ.id)"
          >
            滞留并登记
          </button>
        </div>
      </div>
      <p v-if="!occupancies.length" class="empty-state">暂无分船占用单据</p>
    </article>

    <!-- 滞留弹窗 -->
    <div v-if="detainForm.open" class="modal-backdrop" data-testid="detain-modal">
      <form class="modal" @submit.prevent="submitDetain">
        <h3>船舶滞留登记</h3>
        <p class="page-desc">已开工的船不能改判滞留，将继续按原工作单完工。</p>
        <label class="create-field">
          <span>滞留原因（如外泊暂时到不了）</span>
          <input v-model="detainForm.reason" data-testid="detain-reason-input" required />
        </label>
        <label class="create-field">
          <span>紧急项目（可选，保存为未开工工作单并计入未派工作量）</span>
          <input v-model="detainForm.emergencyItem" data-testid="detain-emergency-input" placeholder="如：主机滑油管泄漏抢修" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="detainForm.open = false">取消</button>
          <button class="btn primary" type="submit" data-testid="submit-detain">确认滞留</button>
        </div>
      </form>
    </div>

    <!-- 第四步：船舶登记受理派用核对 -->
    <article class="panel-card" data-testid="check-card">
      <h4>④ 船舶登记受理派用核对（按分船占用单据，未开工/拆检中严格区分）</h4>
      <div class="check-form">
        <select v-model="checkVesselId" data-testid="check-vessel-select">
          <option v-for="vessel in dueVessels" :key="vessel.vessel_id" :value="vessel.vessel_id">
            {{ vessel.vessel_name }}（#{{ vessel.vessel_id }}）
          </option>
        </select>
        <button class="btn primary" type="button" data-testid="run-check" @click="runCheck">受理核对</button>
      </div>

      <div v-if="dispatchCheck" class="check-result" data-testid="check-result">
        <p>
          受理结论：
          <span class="status-badge" :data-status="dispatchCheck.can_accept ? '已确认' : '待确认'">
            {{ dispatchCheck.can_accept ? '可受理' : '不可受理' }}
          </span>
        </p>
        <p v-if="dispatchCheck.dispatch_window" class="muted-text">
          实际派工窗口（来自分船占用单据 #{{ dispatchCheck.dispatch_window.occupancy_id }}）：
          {{ dispatchCheck.dispatch_window.start }} ~ {{ dispatchCheck.dispatch_window.end }}
          ｜班组：{{ dispatchCheck.dispatch_window.crew }}
          ｜占用状态：{{ dispatchCheck.dispatch_window.occupancy_status }}
        </p>
        <p v-else class="conflict-cell">该船没有成立的实际派工窗口</p>
        <ul v-if="dispatchCheck.reasons.length" class="reason-list">
          <li v-for="(reason, idx) in dispatchCheck.reasons" :key="idx" class="conflict-cell">{{ reason }}</li>
        </ul>
        <div class="check-cols">
          <div>
            <h5>未开工项目（{{ dispatchCheck.unfinished.未开工.length }}）</h5>
            <ul>
              <li v-for="item in dispatchCheck.unfinished.未开工" :key="item.maintenance_id" :data-testid="`check-pending-${item.maintenance_id}`">
                {{ item.item }}（到期 {{ item.due_date }}）
              </li>
              <li v-if="!dispatchCheck.unfinished.未开工.length" class="muted-text">无</li>
            </ul>
          </div>
          <div>
            <h5>拆检中项目（{{ dispatchCheck.unfinished.拆检中.length }}）</h5>
            <ul>
              <li v-for="item in dispatchCheck.unfinished.拆检中" :key="item.maintenance_id" :data-testid="`check-disassembled-${item.maintenance_id}`">
                {{ item.item }}（到期 {{ item.due_date }}）
              </li>
              <li v-if="!dispatchCheck.unfinished.拆检中.length" class="muted-text">无</li>
            </ul>
          </div>
        </div>
        <p class="muted-text">已完工项目：{{ dispatchCheck.finished_count }} 项</p>
      </div>
    </article>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  completeWorkOrder,
  confirmDispatch,
  createInspectionBatch,
  detainVessel,
  fetchBatch,
  fetchDispatchCheck,
  fetchDispatchRequests,
  fetchDueVessels,
  fetchRepairCrews,
  startVesselWork,
  type BatchDetail,
  type DispatchCheck,
  type DispatchRequestRow,
  type DueVessel,
  type OccupancyView,
  type RepairCrew,
} from '@/api/inspection'

const dueVessels = ref<DueVessel[]>([])
const repairCrews = ref<RepairCrew[]>([])
const dispatchRequests = ref<DispatchRequestRow[]>([])
const dispatchCheck = ref<DispatchCheck | null>(null)
const checkVesselId = ref<number | ''>('')
const errorMessage = ref('')
const successMessage = ref('')
const submitting = ref(false)
const selectedVesselIds = ref<number[]>([])

const form = reactive({
  repair_crew_id: '' as number | '',
  window_start: '2026-12-01',
  window_end: '2026-12-05',
})

const detainForm = reactive({ open: false, occupancyId: 0, reason: '', emergencyItem: '' })

const batches = ref<BatchDetail[]>([])

// 逐船分船占用单据由各批次详情聚合而来，保证开工/滞留/完工后视图一致。
const occupancies = computed(() =>
  batches.value.flatMap((detail) => detail.occupancies),
)

function flash(message: string, ok: boolean) {
  if (ok) {
    successMessage.value = message
    errorMessage.value = ''
  } else {
    errorMessage.value = message
    successMessage.value = ''
  }
}

async function reloadAll() {
  try {
    const [due, crews, requests] = await Promise.all([
      fetchDueVessels(),
      fetchRepairCrews(),
      fetchDispatchRequests(),
    ])
    dueVessels.value = due
    repairCrews.value = crews
    dispatchRequests.value = requests
    // 拉取所有涉及批次的最新详情，刷新占用单据与工作单状态
    const batchIds = new Set<number>(requests.map((req) => req.batch_id))
    batches.value = await Promise.all([...batchIds].map((id) => fetchBatch(id)))
    if (checkVesselId.value !== '') {
      await runCheck()
    }
  } catch (error) {
    flash(error instanceof Error ? error.message : '批量送检数据读取失败', false)
  }
}

async function submitBatch() {
  if (!selectedVesselIds.value.length) {
    flash('请至少勾选一艘已到期船', false)
    return
  }
  if (form.repair_crew_id === '') {
    flash('请选择检修班组', false)
    return
  }
  submitting.value = true
  try {
    const result = await createInspectionBatch({
      vessel_ids: selectedVesselIds.value,
      repair_crew_id: Number(form.repair_crew_id),
      window_start: form.window_start,
      window_end: form.window_end,
    })
    flash(result.message, true)
    selectedVesselIds.value = []
    await reloadAll()
  } catch (error) {
    flash(error instanceof Error ? error.message : '批量送检失败', false)
  } finally {
    submitting.value = false
  }
}

async function onConfirmDispatch(requestId: number) {
  try {
    const result = await confirmDispatch(requestId)
    flash(result.message, true)
    await reloadAll()
  } catch (error) {
    flash(error instanceof Error ? error.message : '派工确认失败', false)
  }
}

async function onStart(occupancyId: number) {
  try {
    const result = await startVesselWork(occupancyId)
    flash(result.message, true)
    await reloadAll()
  } catch (error) {
    flash(error instanceof Error ? error.message : '开工失败', false)
  }
}

function openDetain(occupancyId: number) {
  detainForm.open = true
  detainForm.occupancyId = occupancyId
  detainForm.reason = ''
  detainForm.emergencyItem = ''
}

async function submitDetain() {
  try {
    const result = await detainVessel(
      detainForm.occupancyId,
      detainForm.reason,
      detainForm.emergencyItem,
    )
    detainForm.open = false
    flash(result.message, true)
    await reloadAll()
  } catch (error) {
    flash(error instanceof Error ? error.message : '滞留登记失败', false)
  }
}

async function onCompleteWorkOrder(maintenanceId: number) {
  try {
    const result = await completeWorkOrder(maintenanceId)
    flash(result.message, true)
    await reloadAll()
  } catch (error) {
    flash(error instanceof Error ? error.message : '完工失败', false)
  }
}

async function runCheck() {
  if (checkVesselId.value === '') return
  try {
    dispatchCheck.value = await fetchDispatchCheck(Number(checkVesselId.value))
  } catch (error) {
    flash(error instanceof Error ? error.message : '派用核对失败', false)
  }
}

onMounted(reloadAll)
</script>

<style scoped>
.inspection-panel {
  margin: 16px 0 24px;
  border-top: 2px dashed var(--border);
  padding-top: 16px;
}
.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
}
.panel-card {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px;
  margin-bottom: 16px;
}
.panel-card h4 {
  margin: 0 0 10px;
}
.dispatch-form {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: flex-end;
  margin-top: 12px;
}
.item-chip {
  display: inline-block;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 2px 8px;
  margin: 2px 4px 2px 0;
  font-size: 12px;
  background: #f8fafc;
}
.item-chip[data-state='拆检中'] {
  border-color: #3b82f6;
  color: #1d4ed8;
}
.item-chip[data-state='已完工'] {
  border-color: #22c55e;
  color: #15803d;
}
.item-chip.emergency {
  border-color: #ef4444;
  color: #b91c1c;
  background: #fef2f2;
}
.status-badge {
  display: inline-block;
  border-radius: 10px;
  padding: 2px 10px;
  font-size: 12px;
  background: #e2e8f0;
}
.status-badge[data-status='已确认'],
.status-badge[data-status='已排期'],
.status-badge[data-status='已完工'] {
  background: #dcfce7;
  color: #15803d;
}
.status-badge[data-status='检修中'],
.status-badge[data-status='拆检中'] {
  background: #dbeafe;
  color: #1d4ed8;
}
.status-badge[data-status='待确认'],
.status-badge[data-status='未排上'] {
  background: #fef9c3;
  color: #a16207;
}
.status-badge[data-status='滞留'] {
  background: #fee2e2;
  color: #b91c1c;
}
.conflict-cell {
  color: #b42318;
  font-size: 12px;
}
.muted-text {
  color: var(--muted);
  font-size: 12px;
}
.occupancy-box {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  margin-bottom: 12px;
  background: #fcfdff;
}
.occupancy-box[data-status='滞留'] {
  border-color: #fca5a5;
  background: #fff7f7;
}
.occupancy-box[data-status='未排上'] {
  border-style: dashed;
}
.occupancy-head {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  margin-bottom: 8px;
}
.inner-table {
  margin: 8px 0;
}
.occupancy-actions {
  display: flex;
  gap: 8px;
}
.detain-reason {
  color: #b91c1c;
  font-size: 13px;
}
.emergency-line {
  font-size: 13px;
}
.check-form {
  display: flex;
  gap: 10px;
  margin-bottom: 12px;
}
.check-cols {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
  margin-top: 8px;
}
.reason-list {
  margin: 6px 0;
  padding-left: 18px;
}
.success-text {
  color: #15803d;
}
select {
  padding: 7px 10px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
}
</style>
