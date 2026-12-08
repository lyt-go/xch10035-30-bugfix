# 古树名木保护管理系统

古树保护工程师、巡护技师和养护专员共同管理古树名木保护信息，记录生长监测数据，制定养护方案后按规程编制保护档案。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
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
| 古树登记 | `tree_register` | 古树档案 | 古树编号、树种名称、树龄估算 |
| 生长监测 | `growth_monitor` | 监测记录 | 监测编号、古树编号、新梢长度 |
| 土壤检测 | `soil_test` | 检测记录 | 检测编号、古树编号、有机质含量 |
| 养护方案 | `conserve_plan` | 养护方案 | 方案编号、古树编号、养护类型 |
| 病虫害防治 | `pest_control` | 防治记录 | 防治编号、古树编号、害虫种类 |
| 空洞探测 | `cavity_detect` | 探测记录 | 探测编号、古树编号、探测方法 |
| 修剪记录 | `pruning_record` | 修剪记录 | 修剪编号、古树编号、修剪部位 |
| 支撑加固 | `support_install` | 加固记录 | 加固编号、古树编号、支撑类型 |
| 根系保护 | `root_protect` | 保护记录 | 记录编号、古树编号、根系裸露 |
| 树干测量 | `trunk_measure` | 测量记录 | 测量编号、古树编号、胸径CM |
| 叶片分析 | `leaf_analysis` | 分析记录 | 分析编号、古树编号、叶片含氮 |
| 灌溉记录 | `irrigation_log` | 灌溉记录 | 灌溉编号、古树编号、灌溉方式 |
| 铭牌管理 | `heritage_sign` | 铭牌档案 | 铭牌编号、古树编号、铭牌材质 |
| 光照条件 | `light_condition` | 光照记录 | 记录编号、古树编号、光照强度 |
| 风险评估 | `risk_assess` | 评估记录 | 评估编号、古树编号、倒伏风险 |
| 施肥方案 | `fertilizer_plan` | 施肥记录 | 施肥编号、古树编号、肥料类型 |
| 周边环境 | `surround_env` | 环境记录 | 记录编号、古树编号、硬化面积 |
| 繁殖培育 | `propagation` | 繁殖记录 | 繁殖编号、母树编号、繁殖方式 |
| 应急救护 | `emergency_rescue` | 救护记录 | 救护编号、古树编号、受灾类型 |
| 保护档案 | `archive_report` | 档案记录 | 档案编号、古树编号、档案类型 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## P2 虫情跨入口协同（关联回执 / 接办 / 复查更正）

病虫害防治列表、风险评估候选、运营概览古树全景曾经各自按“古树编号 + 状态匹配”
猜测关联，P2（`PEST-0002` / `pest_control` id=2 / `TREE-0001`）确认控制后会出现
“防治列表已控制、风险候选仍残留、全景链路消失”的不一致。现在三个入口统一以
**有效关联回执**（`app/services/pest_handoff.py`，集合 `handoff_receipt` 等）为依据：

- 种子防治记录首次被协同接口读取时自动补齐已核验回执（幂等、可追溯）。
- `GET /api/risk-candidates`（别名 `/api/risk_assess/candidates` 等）只返回
  “有效回执 + 当前仍有现患依据”的部位；已控制且无同部位新现患复查更正的记录
  不会作为未处置虫情进入候选（`?include_non_actionable=true` 可查看排除原因）。
- `POST /api/review-acceptances`（别名 `/api/risk_assess/accept`、
  `/api/pest_control/2/accept`）凭回执接办，记录实际复核虫情范围；同一部位
  同时至多一个可执行接办（`已接办/已出工/复核中`），重复接办幂等返回原单。
- `POST /api/pest-corrections`（别名 `/api/pest_control/2/corrections`、
  通用动作 `POST /api/pest_control/2/actions {"action":"复查更正"}`）登记巡护员
  同部位复查更正与新现患证据。
- `POST /api/review-acceptances/{id}/dispatch` 记录出工（谁已出工入台账）；
  `POST /api/review-acceptances/{id}/reopen` 在更正后核对原接办：
  有出工事实 → `continue_original`（沿用原出工，同一记录回到复核中）；
  无出工 → `reaccept`（新建子接办，原单终止留痕，旧资格不恢复）。
- `POST /api/review-acceptances/{id}/complete` 提交复核结果并回写防治记录
  （`最近复核结论/复核轨迹/下一轮检查日期`），原防治班可用通用动作
  `办理下轮检查` 安排下一轮。
- `POST /api/link-receipts/{id}/cancel` 取消回执会同步终止其名下活动接办，
  候选与 `/api/tree-cross-view/{tree}` 全景分别呈现剔除与“已取消关联”。
- `GET /api/pest_control/{id}/handoff-trace` 与 `GET /api/work-events`
  提供回执、更正、接办、出工/控制/重开的完整追溯。

前端在导航「虫情接办协同」（`/handoff`，`frontend/src/views/HandoffView.vue`）
提供候选接办、更正登记、出工、重开核对、复核回写、回执取消与台账的完整操作台；
风险评估与病虫害防治列表页顶部也有协同台入口。场景测试见
`backend/tests/test_p2_handoff.py`（含控制先确认、更正冲突、双分支重开、
并发唯一复核、回写与取消同步）。

