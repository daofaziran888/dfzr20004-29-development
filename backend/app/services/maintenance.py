"""船舶维保领域服务：关联船舶，并承载「批量送检」编排。

业务背景
--------
维保过去逐船安排，缺少同一检修班组一次接收多船的入口。本服务在通用
维保记录（工作单）之上新增一组批量送检领域对象：

- inspection_batch  批量送检单：值班员一次多选已到期船发起的送检批次
- vessel_occupancy  分船占用单据：每船一份，记录该船实际派工窗口与项目
- dispatch_request  派工申请：班组侧的确认凭据，同一班组同一时段只能确认一份

关键约束
~~~~~~~~
1. 同一班组、同一时段只允许一份「已确认」派工申请；冲突申请保持待确认。
2. 已开工的船按原工作单继续完工，不受后续排不上、滞留等影响。
3. 没排上的船保留到期项目与未派工作量（工作单不删除、状态保持未开工）。
4. 船舶登记受理派用请求时按分船占用单据核对实际派工窗口和未完成项目，
   未开工项目与已经拆检的工作严格区分，不能混成同一状态。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 维保工作单（maintenance 行）的项目级状态。
WORK_PENDING = "未开工"
WORK_DISASSEMBLED = "拆检中"
WORK_FINISHED = "已完工"
WORK_ORDER_STATES = [WORK_PENDING, WORK_DISASSEMBLED, WORK_FINISHED]

# 分船占用单据状态。
OCC_SCHEDULED = "已排期"        # 派工申请已确认，班组占用窗口成立
OCC_WORKING = "检修中"          # 该船已开工
OCC_FINISHED = "已完工"         # 该船全部工作单完工
OCC_DETAINED = "滞留"           # 外泊/到不了等原因滞留，窗口顺延
OCC_UNSCHEDULED = "未排上"      # 班组时段冲突，本批次没排上

# 派工申请状态。
DISPATCH_PENDING = "待确认"
DISPATCH_CONFIRMED = "已确认"
DISPATCH_REJECTED = "已驳回"

BATCH_CREATED = "已创建"
BATCH_PARTIAL = "部分排期"
BATCH_ALL_SCHEDULED = "全部排期"

TODAY = date(2026, 11, 28)


def _next_id(table: str) -> int:
    return max((int(row.get("id", 0)) for row in store.rows(table)), default=0) + 1


def _parse_day(value: Any) -> date | None:
    """宽松解析 YYYY-MM-DD（或带时间的字符串），失败返回 None。"""
    if value in (None, ""):
        return None
    text = str(value).strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _windows_overlap(start_a: str, end_a: str, start_b: str, end_b: str) -> bool:
    """两个 [start, end] 闭区间窗口是否重叠。"""
    sa, ea = _parse_day(start_a), _parse_day(end_a)
    sb, eb = _parse_day(start_b), _parse_day(end_b)
    if None in (sa, ea, sb, eb):
        # 日期不可解析时退化为字符串相等判断，避免误判冲突。
        return start_a == start_b and end_a == end_b
    return sa <= eb and sb <= ea


class MaintenanceService(BaseModuleService):
    MODULE = "maintenance"
    ENTITY = "维保记录"
    OPERATION_TERM = "安排维保"
    LIST_FIELDS = ["维保项目", "维保周期", "上次维保日", "下次到期", "工作单状态", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["维保项目", "维保周期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"安排维保": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    REF_FIELDS = ["vessel_id"]

    # ── 通用登记的兼容：新建维保时默认带上工作单状态 ───────────────────

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is not None:
            # 工作单状态由状态机管理，登记时一律未开工，忽略外部传入值。
            entry["工作单状态"] = WORK_PENDING
        return entry, missing

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        # 撤回的是单据登记状态，不改变项目级工作单状态（未开工/拆检中/已完工）。
        return super().run_action(entry_id, action)

    # ── 到期船与未派工作量 ─────────────────────────────────────────────

    def due_vessels(self) -> list[dict[str, Any]]:
        """返回有到期维保项目的船舶及逐船到期项目、未派工作量。"""
        result: list[dict[str, Any]] = []
        for vessel in sorted(store.rows("vessel"), key=lambda row: int(row.get("id", 0))):
            vessel_id = int(vessel["id"])
            due_items = [
                row for row in store.rows("maintenance")
                if row.get("vessel_id") == vessel_id
                and self._is_due(row)
                and row.get("工作单状态", WORK_PENDING) != WORK_FINISHED
            ]
            if not due_items:
                continue
            undispatched = [row for row in due_items if row.get("工作单状态", WORK_PENDING) == WORK_PENDING]
            result.append({
                "vessel_id": vessel_id,
                "vessel_name": vessel.get("船名", f"船舶{vessel_id}"),
                "due_count": len(due_items),
                "undispatched_count": len(undispatched),
                "due_items": [
                    {
                        "maintenance_id": row["id"],
                        "item": row.get("维保项目"),
                        "due_date": row.get("下次到期"),
                        "work_state": row.get("工作单状态", WORK_PENDING),
                    }
                    for row in due_items
                ],
            })
        return result

    @staticmethod
    def _is_due(row: dict[str, Any]) -> bool:
        due = _parse_day(row.get("下次到期"))
        return due is not None and due <= TODAY

    # ── 批量送检 ───────────────────────────────────────────────────────

    def create_inspection_batch(
        self,
        vessel_ids: list[int],
        repair_crew_id: int,
        window_start: str,
        window_end: str,
        *,
        operator: str = "值班员",
        per_vessel_windows: dict[int, dict[str, str]] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """多选已到期船发起一次批量送检。

        逐船生成：分船占用单据 + 班组派工申请。同一班组同一时段只允许
        一份已确认派工，第一艘（按 vessel_id 排序）排上，其余申请标记
        时间冲突、占用单据落为「未排上」，其到期项目与未派工作量保留。
        """
        if not vessel_ids:
            return None, "请至少选择一艘送检船舶"
        crew = store.find("repair_crew", repair_crew_id)
        if crew is None:
            return None, f"检修班组 {repair_crew_id} 不存在"
        if not _parse_day(window_start) or not _parse_day(window_end):
            return None, "派工窗口起止日期格式应为 YYYY-MM-DD"
        if _parse_day(window_start) > _parse_day(window_end):
            return None, "派工窗口开始日期不能晚于结束日期"

        # 去重并保持值班员选择顺序；校验船舶存在且确有到期项目。
        ordered_ids: list[int] = []
        for vid in vessel_ids:
            if vid not in ordered_ids:
                ordered_ids.append(int(vid))
        due_map = {item["vessel_id"]: item for item in self.due_vessels()}
        for vid in ordered_ids:
            if store.find("vessel", vid) is None:
                return None, f"船舶 {vid} 不存在，无法送检"
            if vid not in due_map:
                return None, f"船舶 {vid} 没有已到期且未完工的维保项目，不在可送检范围"

        batch_id = _next_id("inspection_batch")
        batch = {
            "id": batch_id,
            "status": BATCH_CREATED,
            "pending": True,
            "abnormal": False,
            "批次编号": f"INSP-2026-{batch_id:04d}",
            "repair_crew_id": repair_crew_id,
            "repair_crew_name": crew.get("班组名称"),
            "window_start": window_start,
            "window_end": window_end,
            "发起人": operator,
            "vessel_ids": ordered_ids,
            "scheduled_vessel_ids": [],
            "unscheduled_vessel_ids": [],
            "备注说明": "值班员批量送检，多选到期船一次派给同一检修班组",
        }
        store.rows("inspection_batch").append(batch)

        # 已确认的班组占用：按 (crew, 窗口) 维度判断，同一时段只占一次。
        for index, vessel_id in enumerate(ordered_ids):
            window = (per_vessel_windows or {}).get(vessel_id) or {}
            v_start = window.get("start") or window_start
            v_end = window.get("end") or window_end
            due_info = due_map[vessel_id]

            occupancy = {
                "id": _next_id("vessel_occupancy"),
                "status": OCC_UNSCHEDULED,
                "pending": True,
                "abnormal": False,
                "batch_id": batch_id,
                "vessel_id": vessel_id,
                "vessel_name": due_info["vessel_name"],
                "repair_crew_id": repair_crew_id,
                "repair_crew_name": crew.get("班组名称"),
                "申请窗口开始": v_start,
                "申请窗口结束": v_end,
                "实际窗口开始": None,
                "实际窗口结束": None,
                "到期项目数": due_info["due_count"],
                "未派工作量": due_info["undispatched_count"],
                "maintenance_ids": [item["maintenance_id"] for item in due_info["due_items"]],
                "滞留原因": None,
                "紧急项目": [],
                "备注说明": "分船占用单据，随批量送检自动生成",
            }
            conflict = self._crew_window_conflict(repair_crew_id, v_start, v_end, exclude_requests=set())
            request = {
                "id": _next_id("dispatch_request"),
                "status": DISPATCH_PENDING,
                "pending": True,
                "abnormal": bool(conflict),
                "batch_id": batch_id,
                "occupancy_id": occupancy["id"],
                "vessel_id": vessel_id,
                "vessel_name": due_info["vessel_name"],
                "repair_crew_id": repair_crew_id,
                "repair_crew_name": crew.get("班组名称"),
                "window_start": v_start,
                "window_end": v_end,
                "冲突说明": conflict,
                "排队序号": index + 1,
            }

            if conflict:
                occupancy["备注说明"] = f"班组时段冲突未排上：{conflict}；到期项目与未派工作量保留"
            else:
                # 第一份不冲突的申请直接确认，班组在该窗口被占用一次。
                request["status"] = DISPATCH_CONFIRMED
                request["pending"] = False
                request["冲突说明"] = None
                occupancy["status"] = OCC_SCHEDULED
                occupancy["实际窗口开始"] = v_start
                occupancy["实际窗口结束"] = v_end
                occupancy["pending"] = False
                batch["scheduled_vessel_ids"].append(vessel_id)

            store.rows("vessel_occupancy").append(occupancy)
            store.rows("dispatch_request").append(request)

        batch["unscheduled_vessel_ids"] = [
            vid for vid in ordered_ids if vid not in batch["scheduled_vessel_ids"]
        ]
        batch["status"] = (
            BATCH_ALL_SCHEDULED
            if not batch["unscheduled_vessel_ids"]
            else BATCH_PARTIAL if batch["scheduled_vessel_ids"] else BATCH_CREATED
        )
        batch["abnormal"] = bool(batch["unscheduled_vessel_ids"])
        return self.get_inspection_batch(batch_id), ""

    def _crew_window_conflict(
        self,
        repair_crew_id: int,
        start: str,
        end: str,
        *,
        exclude_requests: set[int],
    ) -> str | None:
        """返回冲突说明；同一班组同一时段已有已确认派工即冲突。"""
        for req in store.rows("dispatch_request"):
            if req.get("id") in exclude_requests:
                continue
            if req.get("repair_crew_id") != repair_crew_id:
                continue
            if req.get("status") != DISPATCH_CONFIRMED:
                continue
            if _windows_overlap(start, end, req.get("window_start"), req.get("window_end")):
                return (
                    f"班组「{req.get('repair_crew_name')}」在 {req.get('window_start')}~"
                    f"{req.get('window_end')} 已确认船舶「{req.get('vessel_name')}」的派工，"
                    "同一时段只能确认一份派工"
                )
        return None

    # ── 派工申请确认/驳回（班组侧） ────────────────────────────────────

    def confirm_dispatch(self, request_id: int) -> tuple[dict[str, Any] | None, str]:
        req = store.find("dispatch_request", request_id)
        if req is None:
            return None, f"派工申请 {request_id} 不存在或已归档"
        if req["status"] == DISPATCH_CONFIRMED:
            return req, "该派工申请已是已确认状态"
        conflict = self._crew_window_conflict(
            req["repair_crew_id"], req["window_start"], req["window_end"],
            exclude_requests={request_id},
        )
        if conflict:
            req["冲突说明"] = conflict
            req["abnormal"] = True
            return None, f"无法确认派工：{conflict}"

        req["status"] = DISPATCH_CONFIRMED
        req["pending"] = False
        req["abnormal"] = False
        req["冲突说明"] = None

        occupancy = store.find("vessel_occupancy", req["occupancy_id"])
        if occupancy and occupancy["status"] == OCC_UNSCHEDULED:
            occupancy["status"] = OCC_SCHEDULED
            occupancy["pending"] = False
            occupancy["实际窗口开始"] = req["window_start"]
            occupancy["实际窗口结束"] = req["window_end"]
            batch = store.find("inspection_batch", req["batch_id"])
            if batch and req["vessel_id"] not in batch["scheduled_vessel_ids"]:
                batch["scheduled_vessel_ids"].append(req["vessel_id"])
                if req["vessel_id"] in batch["unscheduled_vessel_ids"]:
                    batch["unscheduled_vessel_ids"].remove(req["vessel_id"])
                batch["status"] = (
                    BATCH_ALL_SCHEDULED if not batch["unscheduled_vessel_ids"] else BATCH_PARTIAL
                )
                batch["abnormal"] = bool(batch["unscheduled_vessel_ids"])
        return req, f"班组已确认船舶「{req['vessel_name']}」的派工申请"

    def reject_dispatch(self, request_id: int, reason: str = "") -> tuple[dict[str, Any] | None, str]:
        req = store.find("dispatch_request", request_id)
        if req is None:
            return None, f"派工申请 {request_id} 不存在或已归档"
        if req["status"] == DISPATCH_CONFIRMED:
            return None, "已确认的派工不能直接驳回，请先改派或撤回占用"
        req["status"] = DISPATCH_REJECTED
        req["pending"] = False
        req["冲突说明"] = reason or req.get("冲突说明")
        return req, f"派工申请已驳回：{reason or '窗口冲突'}"

    # ── 开工 / 滞留 / 紧急项目 / 完工 ──────────────────────────────────

    def start_vessel_work(self, occupancy_id: int) -> tuple[dict[str, Any] | None, str]:
        """标记一艘船开工：占用单据进入检修中，未开工工作单转拆检中。"""
        occupancy = store.find("vessel_occupancy", occupancy_id)
        if occupancy is None:
            return None, f"分船占用单据 {occupancy_id} 不存在"
        if occupancy["status"] == OCC_UNSCHEDULED:
            return None, "该船本批次未排上，没有实际派工窗口，不能开工"
        if occupancy["status"] == OCC_DETAINED:
            return None, "该船处于滞留状态，解除滞留后才能开工"
        if occupancy["status"] == OCC_WORKING:
            return occupancy, "该船已在检修中"
        if occupancy["status"] == OCC_FINISHED:
            return occupancy, "该船已完工"

        moved: list[int] = []
        for mid in occupancy["maintenance_ids"]:
            work = store.find("maintenance", mid)
            if work and work.get("工作单状态", WORK_PENDING) == WORK_PENDING:
                work["工作单状态"] = WORK_DISASSEMBLED
                moved.append(mid)
        occupancy["status"] = OCC_WORKING
        occupancy["pending"] = False
        return occupancy, f"船舶「{occupancy['vessel_name']}」已开工，{len(moved)} 张工作单转入拆检中"

    def detain_vessel(
        self,
        occupancy_id: int,
        reason: str,
        *,
        emergency_item: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        """外泊到不了等原因滞留：未开工船可滞留，已开工船按原工作单继续。"""
        occupancy = store.find("vessel_occupancy", occupancy_id)
        if occupancy is None:
            return None, f"分船占用单据 {occupancy_id} 不存在"
        if occupancy["status"] == OCC_WORKING:
            return None, "该船已经开始检修，按原工作单继续完工，不能改判滞留"
        if occupancy["status"] == OCC_FINISHED:
            return None, "该船已完工，无需滞留"
        if not reason.strip():
            return None, "滞留必须填写原因（如外泊未归、暂到不了）"

        occupancy["status"] = OCC_DETAINED
        occupancy["pending"] = True
        occupancy["abnormal"] = True
        occupancy["滞留原因"] = reason.strip()

        message = f"船舶「{occupancy['vessel_name']}」已滞留：{reason.strip()}"
        if emergency_item.strip():
            entry, err = self.add_emergency_item(occupancy_id, emergency_item)
            if err:
                return None, err
            message += f"；已追加紧急项目「{emergency_item.strip()}」"
        return occupancy, message

    def add_emergency_item(self, occupancy_id: int, item_name: str) -> tuple[dict[str, Any] | None, str]:
        """滞留船追加一条紧急维保项目：新建未开工工作单并计入未派工作量。"""
        occupancy = store.find("vessel_occupancy", occupancy_id)
        if occupancy is None:
            return None, f"分船占用单据 {occupancy_id} 不存在"
        if not item_name.strip():
            return None, "紧急项目名称不能为空"

        vessel = store.find("vessel", occupancy["vessel_id"])
        new_id = _next_id("maintenance")
        work = {
            "id": new_id,
            "status": "待确认",
            "pending": True,
            "abnormal": True,
            "vessel_id": occupancy["vessel_id"],
            "维保项目": item_name.strip(),
            "维保周期": "紧急插单",
            "上次维保日": "—",
            "下次到期": TODAY.isoformat(),
            "工作单状态": WORK_PENDING,
            "登记编号": f"MAIN-EMG-{new_id:04d}",
            "负责人": vessel.get("负责人") if vessel else "值班员",
            "生效版本": "v1.0",
            "备注说明": f"批量送检滞留期间追加的紧急项目（批次 {occupancy['batch_id']}）",
        }
        store.rows("maintenance").append(work)
        occupancy["maintenance_ids"].append(work["id"])
        occupancy["紧急项目"].append({"maintenance_id": work["id"], "item": work["维保项目"]})
        occupancy["到期项目数"] = len(occupancy["maintenance_ids"])
        occupancy["未派工作量"] = self._undispatched_count(occupancy)
        return work, ""

    def complete_work_order(self, maintenance_id: int) -> tuple[dict[str, Any] | None, str]:
        """单张工作单完工；已开工船上的拆检中工作单按原工作单逐张完工。"""
        work = store.find("maintenance", maintenance_id)
        if work is None:
            return None, f"维保工作单 {maintenance_id} 不存在"
        if work.get("工作单状态") == WORK_FINISHED:
            return work, "该工作单已完工"
        if work.get("工作单状态", WORK_PENDING) == WORK_PENDING:
            return None, "未开工项目不能直接完工，须先随船开工转入拆检中"
        work["工作单状态"] = WORK_FINISHED
        work["pending"] = False

        # 回写关联占用单据：该船全部工作单完工时占用单据完工。
        for occupancy in store.rows("vessel_occupancy"):
            if maintenance_id in occupancy.get("maintenance_ids", []):
                occupancy["未派工作量"] = self._undispatched_count(occupancy)
                if all(
                    (store.find("maintenance", mid) or {}).get("工作单状态") == WORK_FINISHED
                    for mid in occupancy["maintenance_ids"]
                ):
                    occupancy["status"] = OCC_FINISHED
                    occupancy["pending"] = False
                    occupancy["abnormal"] = False
        return work, f"工作单「{work.get('维保项目')}」已完工"

    @staticmethod
    def _undispatched_count(occupancy: dict[str, Any]) -> int:
        return sum(
            1
            for mid in occupancy.get("maintenance_ids", [])
            if (store.find("maintenance", mid) or {}).get("工作单状态", WORK_PENDING) == WORK_PENDING
        )

    # ── 船舶登记受理派用请求：按分船占用单据核对 ───────────────────────

    def vessel_dispatch_check(self, vessel_id: int) -> dict[str, Any]:
        """船舶登记受理派用请求时的核对视图。

        严格区分：实际派工窗口来自分船占用单据；未完成项目再细分为
        「未开工（含滞留追加的紧急项目）」与「拆检中」，绝不混为同一状态。
        """
        vessel = store.find("vessel", vessel_id)
        if vessel is None:
            return {"found": False, "vessel_id": vessel_id, "reasons": [f"船舶 {vessel_id} 不存在"]}

        occupancies = [
            row for row in store.rows("vessel_occupancy")
            if row.get("vessel_id") == vessel_id
        ]
        all_work = [
            row for row in store.rows("maintenance")
            if row.get("vessel_id") == vessel_id
        ]
        pending_items = [w for w in all_work if w.get("工作单状态", WORK_PENDING) != WORK_FINISHED]
        not_started = [w for w in pending_items if w.get("工作单状态", WORK_PENDING) == WORK_PENDING]
        disassembled = [w for w in pending_items if w.get("工作单状态") == WORK_DISASSEMBLED]

        reasons: list[str] = []
        window = None
        active_occupancy = next(
            (occ for occ in occupancies if occ["status"] in (OCC_SCHEDULED, OCC_WORKING, OCC_FINISHED)),
            None,
        )
        if active_occupancy is None:
            reasons.append("该船没有已确认派工对应的分船占用单据，派用窗口未成立")
            detained = next((occ for occ in occupancies if occ["status"] == OCC_DETAINED), None)
            if detained:
                reasons.append(f"该船当前滞留：{detained.get('滞留原因')}")
            unscheduled = next((occ for occ in occupancies if occ["status"] == OCC_UNSCHEDULED), None)
            if unscheduled:
                reasons.append("该船本批次未排上，到期项目与未派工作量保留，待后续窗口")
        else:
            window = {
                "occupancy_id": active_occupancy["id"],
                "start": active_occupancy["实际窗口开始"],
                "end": active_occupancy["实际窗口结束"],
                "crew": active_occupancy["repair_crew_name"],
                "occupancy_status": active_occupancy["status"],
            }
            if disassembled and active_occupancy["status"] != OCC_WORKING:
                reasons.append("存在拆检中工作单但占用单据未进入检修中，状态不一致")
        if not_started and disassembled:
            reasons.append("同时存在未开工与拆检中项目，受理时须分别登记，禁止合并状态")

        return {
            "found": True,
            "vessel_id": vessel_id,
            "vessel_name": vessel.get("船名"),
            "dispatch_window": window,
            "occupancies": [
                {
                    "occupancy_id": occ["id"],
                    "batch_id": occ["batch_id"],
                    "status": occ["status"],
                    "申请窗口": [occ["申请窗口开始"], occ["申请窗口结束"]],
                    "实际窗口": [occ["实际窗口开始"], occ["实际窗口结束"]],
                    "未派工作量": occ["未派工作量"],
                    "滞留原因": occ["滞留原因"],
                }
                for occ in occupancies
            ],
            "unfinished": {
                "未开工": [
                    {"maintenance_id": w["id"], "item": w.get("维保项目"), "due_date": w.get("下次到期")}
                    for w in not_started
                ],
                "拆检中": [
                    {"maintenance_id": w["id"], "item": w.get("维保项目"), "due_date": w.get("下次到期")}
                    for w in disassembled
                ],
            },
            "finished_count": len(all_work) - len(pending_items),
            "can_accept": active_occupancy is not None and not reasons,
            "reasons": reasons,
        }

    # ── 查询汇总 ───────────────────────────────────────────────────────

    def list_inspection_batches(self) -> list[dict[str, Any]]:
        return list(store.rows("inspection_batch"))

    def get_inspection_batch(self, batch_id: int) -> dict[str, Any] | None:
        batch = store.find("inspection_batch", batch_id)
        if batch is None:
            return None
        occupancies = [
            row for row in store.rows("vessel_occupancy") if row.get("batch_id") == batch_id
        ]
        requests = [
            row for row in store.rows("dispatch_request") if row.get("batch_id") == batch_id
        ]
        return {
            "batch": batch,
            "occupancies": [self._occupancy_view(occ) for occ in occupancies],
            "dispatch_requests": requests,
            "summary": {
                "selected": len(batch["vessel_ids"]),
                "scheduled": len(batch["scheduled_vessel_ids"]),
                "unscheduled": len(batch["unscheduled_vessel_ids"]),
                "crew_occupied_once": len(batch["scheduled_vessel_ids"]) <= 1
                or self._single_crew_occupancy(batch, requests),
            },
        }

    @staticmethod
    def _single_crew_occupancy(batch: dict[str, Any], requests: list[dict[str, Any]]) -> bool:
        confirmed = [r for r in requests if r["status"] == DISPATCH_CONFIRMED]
        if len(confirmed) <= 1:
            return True
        # 多份确认时，窗口必须互不重叠才算班组没有被同时段重复占用。
        for i, req_a in enumerate(confirmed):
            for req_b in confirmed[i + 1:]:
                if _windows_overlap(
                    req_a["window_start"], req_a["window_end"],
                    req_b["window_start"], req_b["window_end"],
                ):
                    return False
        return True

    def _occupancy_view(self, occupancy: dict[str, Any]) -> dict[str, Any]:
        view = dict(occupancy)
        view["work_orders"] = [
            {
                "maintenance_id": mid,
                "item": (store.find("maintenance", mid) or {}).get("维保项目"),
                "work_state": (store.find("maintenance", mid) or {}).get("工作单状态", WORK_PENDING),
            }
            for mid in occupancy["maintenance_ids"]
        ]
        return view

    def list_dispatch_requests(self, repair_crew_id: int | None = None) -> list[dict[str, Any]]:
        rows = store.rows("dispatch_request")
        if repair_crew_id is not None:
            rows = [r for r in rows if r.get("repair_crew_id") == repair_crew_id]
        return rows
