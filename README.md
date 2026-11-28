# 内河航运调度中心

船东、船长和调度员共同编排航次计划、过闸排班与货物周转，按同一份运单完成从装港到卸港的全程跟踪。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 船舶登记 | `vessel` | 船舶 | 船名、船舶类型、载重吨位 |
| 船员调配 | `crew` | 船员 | 船员姓名、适任证书、在船职务 |
| 航线编排 | `route` | 航线 | 起点港、终点港、航程公里 |
| 航次计划 | `voyage` | 航次 | 航次编号、计划开航、预计到达 |
| 过闸排班 | `lock_booking` | 过闸申请 | 船闸名称、申请通过时间、排队序号 |
| 货物运单 | `cargo_manifest` | 运单 | 货物品名、托运重量、装货港 |
| 配载方案 | `load_plan` | 配载计划 | 装载顺序、舱位分配、稳性校验 |
| 燃油补给 | `fuel_supply` | 加油记录 | 油品标号、加油数量、补给港口 |
| 港口泊位 | `port_berth` | 泊位 | 泊位编号、靠泊能力、当前占用 |
| 水位监测 | `water_gauge` | 水位记录 | 监测站点、当前水位、警戒水位 |
| 气象预警 | `weather_alert` | 预警通知 | 预警类型、影响航段、预警等级 |
| 货损记录 | `cargo_damage` | 货损报告 | 货损品名、损毁程度、发现时间 |
| 船舶维保 | `maintenance` | 维保记录 | 维保项目、维保周期、上次维保日 |
| 规费结算 | `toll_fee` | 规费账单 | 费用类型、计费标准、应缴金额 |
| 航迹追踪 | `ais_track` | 位置报告 | 经度、纬度、航速节 |
| 航行事件 | `incident_log` | 事件日志 | 事件类型、发生航段、涉事船舶 |
| 卸货交接 | `discharge` | 卸货单 | 卸货港口、收货单位、实卸重量 |
| 禁限航管理 | `season_ban` | 禁限航令 | 禁航河段、禁航原因、开始时间 |

## 船舶维保：批量送检

维保过去逐船安排，值班员缺少把多艘到期船一次送给同一检修班组的入口。
`船舶维保` 工作台（`/maintenance`）下方提供「批量送检」面板，后端领域逻辑集中在
`app/services/maintenance.py`，专用接口在 `app/routers/inspection.py`。

### 领域对象（内存仓库新增表）

| 表 | 单据 | 说明 |
| --- | --- | --- |
| `inspection_batch` | 批量送检单 | 一次多选已到期船发起的送检批次 |
| `vessel_occupancy` | 分船占用单据 | 每船一份，记录申请窗口与**实际派工窗口**、到期项目、未派工作量、滞留与紧急项目 |
| `dispatch_request` | 班组派工申请 | 班组侧确认凭据，同一班组同一时段只能确认一份 |
| `repair_crew` | 检修班组 | 派工承接方 |

维保工作单（`maintenance` 行）在单据登记状态之外另有项目级状态机：
`未开工 → 拆检中 → 已完工`，与分船占用单据状态（`已排期/检修中/已完工/滞留/未排上`）严格分开。

### 关键规则

1. **班组时段唯一**：同一班组、时间重叠的窗口只允许一份「已确认」派工，冲突申请保持「待确认」并带冲突说明，再次确认返回 409。
2. **已开工不回退**：已开工的船按原工作单逐张完工，不能改判滞留；未开工项目不能直接完工。
3. **未排上不丢工作**：没排上的船保留全部到期项目，工作单维持「未开工」，未派工作量不减。
4. **滞留与紧急项目**：未开工船可登记滞留（如外泊暂时到不了），并追加紧急项目；紧急项目是新的未开工工作单，计入未派工作量。
5. **船舶登记受理核对**：`GET /api/maintenance/vessel/{vessel_id}/dispatch-check`
   按分船占用单据核对实际派工窗口，并把未完成项目拆成「未开工」与「拆检中」两个集合，禁止混成同一状态。

### 接口一览（前缀 `/api/maintenance`）

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/due-vessels` | 可送检的到期船、逐船到期项目与未派工作量 |
| GET | `/repair-crews` | 检修班组清单 |
| POST | `/inspection-batches` | 多选到期船发起批量送检 |
| GET | `/inspection-batches`、`/inspection-batches/{id}` | 批次列表/详情（含逐船占用与派工申请） |
| GET | `/dispatch-requests` | 班组派工申请（可按 `repair_crew_id` 过滤） |
| POST | `/dispatch-requests/{id}/confirm`、`/reject` | 班组确认/驳回派工 |
| POST | `/occupancies/{id}/start`、`/detain`、`/emergency-item` | 开工、滞留、追加紧急项目 |
| POST | `/work-orders/{id}/complete` | 拆检中工作单按原工作单完工 |
| GET | `/vessel/{id}/dispatch-check` | 船舶登记受理派用核对 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个模块仍保留独立`backend/app/services/<模块>.py`；纯前端保留
  `frontend/src/domain/<模块>.ts`，负责各模块的业务逻辑。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

