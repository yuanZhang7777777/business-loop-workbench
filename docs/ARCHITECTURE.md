# 经营闭环工作台 · 技术架构说明

> 面向参与本项目的开发者。环境准备、启动命令与常见问题见根目录 [README.md](../README.md)。
> 本文档描述系统结构、数据流与核心业务口径；如与代码不一致，以代码与自动化测试为准。

## 1. 项目概览

经营闭环工作台面向跨境电商事业部，提供经营数据分析、货盘健康与月度计提、自动化调价追踪、亏损订单归因、整改待办闭环等能力。

角色与数据范围：

| 角色 | 说明 | 数据范围 |
| :--- | :--- | :--- |
| 管理层（manager / hr / admin） | 经理 / HR / 系统管理员 | 全量数据，可按主管 / 部门下钻，可进入后台与数据治理 |
| 主管（supervisor） | 负责一个或多个小组 | 本人 + 名下递归下属 |
| 一线运营（operator） | 店铺 / SKU 负责人 | 仅本人名下数据 |

后台账号管理支持独立账号、中文姓名登录、首登强制改密与密码重置；本地演示模式（`DEV_QUICK_LOGIN=true`）额外提供一键切换角色与合成演示账号。

## 2. 系统架构

### 2.1 总体结构

- **后端**：Python 3.12 + FastAPI + SQLAlchemy 2.0。本地默认 SQLite（WAL 模式，`backend/data/workbench.db`），生产可切换 PostgreSQL 16（`DATABASE_URL` / `DB_SCHEMA`）。
- **前端**：React 19 + TypeScript + Vite + TanStack Query + Ant Design 5，Hash 路由单页应用。
- **本地开发**：后端 `127.0.0.1:18092`（`start-local.ps1` 监听 `0.0.0.0:18092`），前端 `127.0.0.1:5174`。
- **单端口部署**：`frontend/dist` 存在时由后端托管静态资源（SPA fallback 防目录穿越），同时提供 `/guide` 员工帮助页。

```text
frontend (React SPA)
  pages → api/hooks (TanStack Query) → /api/*
                                          │
backend (FastAPI)                         ▼
  routers ──▶ scope/query_filters ──▶ services ──▶ SQLAlchemy models ──▶ SQLite / PostgreSQL
                 │                        │
                 │                        ├─ 只读接入外部数据（实盘快照 / 自动化回执 / 数仓包 / 钉钉台账）
                 │                        └─ 写入整改待办、审计、通知记录
                 └─ 鉴权（cookie 会话）+ 三层数据权限裁剪
```

### 2.2 目录结构

```text
backend/
  app/
    main.py                 # FastAPI 入口、路由注册、启动种子初始化、SPA 托管
    config.py               # 全部环境变量的默认值与解析（唯一出处）
    database.py             # Engine / Session / SQLite PRAGMA / 自动补列迁移
    models.py               # ORM 模型（账号组织、经营数据、整改闭环、治理审计）
    security.py             # 密码哈希、登录限流、会话、角色判定
    scope.py                # 三层数据权限解析 resolve_data_scope
    erp_matcher.py          # 负责人姓名 / 别名认人
    query_filters.py        # 通用查询过滤与分页/排序
    seed_loader.py          # 空库合成组织与演示数据初始化
    pinyin_utils.py         # 中文姓名拼音首字母
    routers/                # API 路由层
    services/               # 业务服务（计提、快照、数仓同步、驾驶舱、插件、通知等）
  tests/                    # pytest 合成数据测试
frontend/
  src/
    app/                    # routes.ts / navConfig.tsx / pageRegistry.tsx
    pages/                  # 按业务域划分的页面与子组件
    components/             # 布局、浮窗、共享组件
    context/                # AuthContext / GlobalFilterContext
    api/                    # client.ts 与 TanStack Query hooks
    types/                  # 前后端 TS 契约
    styles/tokens.css       # 设计令牌唯一出处
    utils/                  # 格式化、表格排序
  public/guide.html         # 员工帮助页
scripts/
  gate.ps1                  # 仓库级只读门禁入口
  gate/                     # 行数、卫生、架构红线、PII、样式、冒烟、OpenAPI 检查
  ops/                      # 定时同步与外发脚本模板（占位符由部署环境替换）
  tools/                    # 只读诊断与刷新工具
docs/ARCHITECTURE.md        # 本文档
```

### 2.3 后端模块约定

- 路由层（`routers/`）只负责鉴权、参数校验、调用服务与响应组装；业务计算放在 `services/`。
- `config.py` 集中读取环境变量并提供默认值；业务代码不硬编码绝对路径。
- 所有面向普通用户的查询通过 `resolve_data_scope` 在服务端收敛数据范围，不依赖前端隐藏。
- SQLite 需兼容 3.26：禁止 `NULLS LAST/FIRST`、`RETURNING`、`FILTER` 等高版本语法（门禁会拦截）。
- 经营分析类服务支持 `data_origin`（`synthetic` / `warehouse`）双模式；真实数仓模式由 `hermes_sync` 写入。

## 3. 数据模型

`backend/app/models.py` 中的表按用途分为四组：

| 分组 | 表 | 用途 |
| :--- | :--- | :--- |
| 组织与账号 | `departments`、`users`、`user_aliases`、`session_tokens`、`login_attempts`、`portal_links` | 部门树、账号与别名、会话、登录限流、常用入口 |
| 经营数据 | `shipment_daily_metrics`、`shop_listing_metrics`、`sku_pallet_records`、`clearance_target_progress`、`jiti_daily_trends`、`clearance_ledger_entries`、`loss_order_details`、`order_daily_metrics`、`sku_daily_sale_metrics`、`finance_monthly_metrics` | 发货与营收、店铺刊登、货盘与计提、清仓目标、12.2 计提名单趋势、台账、亏损订单、驾驶舱订单/销售/月度财报 |
| 整改闭环 | `work_batches`、`work_items`、`work_item_events`、`extension_requests` | 待办批次、待办主表、时间线事件、延期审批 |
| 治理与审计 | `upstream_health`、`erp_shop_anomalies`、`notification_logs`、`audit_events`、`system_settings` | 上游健康快照、ERP 认人异常、通知日志、审计、系统设置 |

空库启动时 `seed_if_empty` 创建合成组织与演示数据；`DEV_QUICK_LOGIN=true` 时还会通过 `ensure_cockpit_seed` 补齐驾驶舱合成数据。进入真实数仓模式后，合成补种自动跳过。

## 4. 核心业务口径

### 4.1 月度死库计提（`services/provisioning.py` 唯一实现）

前端只展示后端计算结果，不重算；规则常量通过 `GET /api/pallet/health` 返回供界面说明。

```text
资格：warehouse_type == '海外仓' 且 listing_days > 60
海外在库件数 = overseas_available_qty + public_pool_qty + local_overseas_qty（不含在途）
单位成本价：unit_cost_cny > 0 时直接使用；否则 stock_value_cny / max(1, 在库件数 + 在途件数)

保留天数：daily_sales < 0.3 → 90 天
          0.3 ≤ daily_sales ≤ 1 → 150 天
          daily_sales > 1 → 300 天
保留件数 = daily_sales × 保留天数
超储件数 = max(0, 海外在库件数 − 保留件数)
月度计提 = 资格成立 ? 超储件数 × 单位成本价 : 0
```

- **30 天准计提预警**：海外仓、`31 ≤ listing_days ≤ 60` 且海外在库件数 > 保留件数时，给出预计计提金额与距门槛天数（不扣减自然销售，按上限估算）。
- **双红线**：计提 / 近 30 天滚动发货营收 ≤ 2%；计提 / 海外在库货值 ≤ 15%。状态分 `pass / watch / breach / na`，团队红绿灯取较差目标。
- **四色资产健康结构**：按优先级互斥归类为「计提清仓盘 → 慢动销预警盘 → ≤60 天新品盘 → 优质健康盘」，四类货值合计等于全盘货值。
- **在库周转 / 总周转**：采用金额加权周转，排除 `plm_position == '标识符'` 及单价 `< ¥0.01` 的虚拟占位码；分母为 0 时返回 `null`。
- 术语区分：**「12.2 计提名单」** 是清仓专项历史名单字段（`jiti_daily_trends`，`is_accrual`）；**「月度计提」** 是上述 `prov_*` 口径。界面文案必须写全称。

### 4.2 三大实盘快照（只读接入）

`services/real_data_ingestor.py` 与 `services/real_snapshot_hermes.py` 只读解析上游自动化产出，绝不回写：

| 来源 | 环境变量 | 内容 |
| :--- | :--- | :--- |
| S1 自动调价效果追踪 | `REPRICE_TRACKING_DIR` | `latest_effect_report.json` 或 `effect_tracking_deploy_receipt_*.json` |
| S2 大货 20 天执行回执 | `BIG_GOODS_EXEC_ROOT` | `execution_final_receipt_summary_*.json` / `execution_readback_*.json` |
| S3 未发货两班自动化 | `UNSHIPPED_DELIVERY_ROOT` | `shift_run_manifest.json` 与 `01_/02_/03_*.xlsx` |

发现规则：按文件名日期 / 目录日期取最新，同日期优先同目录产物；按 `(path, size, mtime)` 指纹写入 `REAL_SNAPSHOT_CACHE_DIR`，一致性命中缓存。响应状态分 `fresh / stale / missing / error`，数据缺失时返回空结构与友好提示，不返回 500。行内负责人经 `erp_matcher` 认人后纳入统一权限裁剪。

### 4.3 Hermes 自动化回执与定时任务全景

`services/hermes_automation_hub.py` 只读解析 `HERMES_AUTOMATION_ROOT`（可回退 `HERMES_PROJECTS_ROOT/output`），覆盖 6 类自动化产出（A1 每日补空、A2 周五定位修改、A3 周一 5 档拉单调价、A4 大货 20 天日更、A5 策略注册表、A6 已发货亏损日更），对应接口：

- `GET /api/automation/cron-hub`、`GET /api/automation/cron-hub/{job_key}/logs`
- `GET /api/pallet/positioning-updates`
- `GET /api/losses/shipped-automation`、`/api/losses/shipped-automation/items`

自动化运行日志查看限定任务白名单、尾部读取、凭据脱敏，且不向非管理员返回服务器路径。

### 4.4 真实数仓两段式同步与财务对账

原则：① 上游只读；② 抽取与入库解耦；③ 单事务原子替换 10 张经营分析表；④ 财务对账门禁（9 项核心指标误差 ≤ `HERMES_RECONCILE_TOLERANCE_CNY`，默认 ¥0.01）；⑤ 非破坏（不触碰账号、待办、审批、审计等）。

```text
Stage 1  hermes_extractor  ──▶  latest_bundle.jsonl.gz（hermes_bundle.v1，gzip JSONL）
          读 F01/O01/P04 等只读文件与 PG16 台账 → 归一化聚合 → reconciliation_snapshot

层 1      hermes_reconcile  ──▶  包内快照 vs 权威基准（可独立 CLI，超差退出码 1）

Stage 2   hermes_sync       ──▶  校验 header/footer/列/行数 → SQLite 热备份（保留 N 份）
                                 → 单事务替换 10 表 → 认人 → 刷新异常店铺/回填待办
                                 → 层 2 对账（库 vs 包/基准）→ 写同步状态与审计 → COMMIT
```

常用命令（在 `backend/` 下执行）：

```powershell
python -m app.services.hermes_extractor --hermes-root <只读根目录> --with-pg --out ..\backend\data\hermes_sync\latest_bundle.jsonl.gz
python -m app.services.hermes_reconcile --bundle ..\backend\data\hermes_sync\latest_bundle.jsonl.gz
python -m app.services.hermes_sync --bundle ..\backend\data\hermes_sync\latest_bundle.jsonl.gz
```

- 后台接口：`GET /api/admin/sync-health`、`POST /api/admin/warehouse/import-bundle`（系统管理员专属）、`POST /api/admin/real-snapshots/refresh`。
- Stage 1 仅依赖标准库（可选 `python_calamine` / `openpyxl` / `psycopg`），不得 import `models/database/fastapi/sqlalchemy`，可独立放在 Hermes 临时目录执行。
- bundle 只包含文件 basename，不含绝对路径、主机地址或凭据；bundle 内含真实姓名与订单号，只能存放在 `backend/data/`（已在 `.gitignore`），不得入库。
- 真实数仓模式下 `COCKPIT_SYNTHETIC_BACKFILL` 等合成补种自动跳过。

### 4.5 清仓台账与只读外部标识

- 清仓台账（`services/clearance_ledger.py` / `clearance_ledger_sync.py`）为只读快照，按当前货盘权限筛选后分页展示；真实文档节点与工作表 ID 通过 `CLEARANCE_NODE_ID`、`CLEARANCE_SHEET_ID` 注入，未配置时使用合成占位标识。外部 DWS 命令路径通过 `DWS_BIN` 指定。
- 历史行动单链接映射通过 `ACTION_LEGACY_ENTRY_ID`、`ACTION_LEGACY_DOC_ID`、`ACTION_NODE_ID` 注入，未配置时使用合成占位标识。
- 组织过渡负责人通过 `HERMES_TRANSITION_OWNERS` 配置；小组归属使用 `group1_shop_daily/department_owner_map.csv`。

### 4.6 热插拔插件（全量货盘极速趋势）

- 插件注册中心：`services/plugin_registry.py`、`services/sku_panel_plugin.py`、`routers/plugins.py`。
- 接口：`GET /api/plugins/registry`、`GET /api/plugins/sku-panel/status`、`POST /api/plugins/sku-panel/refresh`、`GET /api/plugins/sku-panel/app/{asset_path}`。
- 服务端按 `resolve_data_scope` 对 SCWP v2 二进制分片做三层裁剪后再返回，确保非授权行零传输；资源路径做白名单与目录穿越校验。配置项以 `SKU_PANEL_*` 环境变量控制。

### 4.7 整改待办闭环

- 待办由各数据页勾选后通过 `POST /api/dashboard/dispatch` 或 `POST /api/tasks/quick-create` 创建，支持来源去重键 `ref_key` / `business_key`；状态流转与时间线记录在 `work_items`、`work_item_events`。
- 延期审批：`POST /api/tasks/extensions`、`POST /api/tasks/extensions/{ext_id}/decide`。
- 效果回验：`services/effect_recheck.py` 在建单基线之后对比最新指标，标记 `improved / unchanged / worsened`；数仓导入成功后自动触发，也可由管理员调用 `POST /api/admin/tasks/recheck-effects`。
- 钉钉外发为可选的 `DINGTALK_DRY_RUN=true` 沙盒默认，外发器支持试跑、白名单与防重发；未配置凭据时只记录不外发。

## 5. API 约定

- 鉴权：登录后签发会话 cookie（`wb_session`，`SESSION_DAYS` 默认 30 天），敏感接口按角色与数据范围校验。
- 通用约定：JSON 响应；分页接口返回统一分页结构；服务端排序支持升降序且空值置底；错误使用 FastAPI `HTTPException` 状态码与 `detail`。
- 安全：非管理员接口不返回服务器文件路径、原始凭据；登录密码使用 PBKDF2-SHA256（120,000 次迭代）加盐存储；首次登录强制改密；登录失败限流记录在 `login_attempts`。
- 本地开发且 `DEV_QUICK_LOGIN=true` 时可访问 `/docs`（OpenAPI 3.1）查看完整契约。

主要路由分组（完整清单以 `/openapi.json` 与 `routers/` 为准）：

| 分组 | 前缀 | 主要能力 |
| :--- | :--- | :--- |
| 认证与入口 | `/api/auth/*`、`/api/portal/links` | 登录/登出/当前用户/改密/开发模式切换/常用入口 |
| 经营分析与店铺 | `/api/dashboard/*` | meta、overview、shops、skus(+export)、clearance、losses、dispatch |
| 综合驾驶舱 | `/api/dashboard/cockpit/*` | summary、insights、refund-skus、heatmap、finance-monthly |
| 货盘 | `/api/pallet/*` | health、repricing-tracking(+exceptions)、repricing-rules、positioning-updates |
| 亏损与自动化 | `/api/losses/*`、`/api/automation/*` | unshipped-automation(+orders)、shipped-automation(+items)、cron-hub(+logs) |
| 整改待办 | `/api/tasks/*` | items、floating-summary、assignees、review-stats、quick-create、paste-split、status、extensions |
| 后台治理 | `/api/admin/*` | 组织/账号、ERP 认人、常用入口、设置、通知、审计、同步健康、数仓导入、效果回验 |
| 插件 | `/api/plugins/*` | registry、sku-panel status/refresh/app |

## 6. 前端结构与视觉规范

- **路由与导航**：`app/routes.ts` 定义 `PageKey` 与 Hash 路由；`app/navConfig.tsx` 定义四个业务域（业绩与店铺 / 货盘与调价 / 亏损订单 / 整改流转与待办）及后台入口；`app/pageRegistry.tsx` 懒加载页面。
- **全局上下文**：`GlobalFilterContext` 保存跨页筛选（时间窗、主管、平台、站点、货盘等，持久化到 `sessionStorage`）；主管下钻锁定与定位模式由顶栏状态承载。
- **数据请求**：页面只通过 `api/hooks` 中的 TanStack Query hooks 调用后端；`queryKey` 包含筛选条件，`staleTime` 默认 60s。
- **页面动线**：数据页统一采用「红线/达标总览 → 异常排行 → 明细筛查与一键派单」三段式，并补齐 Loading / Empty / Error / 数据新鲜度四态。
- **视觉令牌**（`frontend/src/styles/tokens.css` 为唯一出处）：纯白主画布 `#ffffff` + 浅暖灰侧栏 `#f7f7f9`，`1px #e8eaef` 极细描边，表格去竖线；主色 Mixpanel 靛紫 `#5c4ce6`（纯平无渐变）；状态色只表达语义且必须配文字，文本对比度 ≥ 4.5:1；卡片圆角上限 `10px`；禁用线性/径向/锥形渐变、玻璃拟态、装饰性动效与数据格 emoji。
- **数字展示**：统一 `tabular-nums`，表格数值列右对齐；金额、比率、百分点格式化集中在 `utils/format.ts`。

## 7. 本地数据模式与配置

- 默认空库启动自动生成合成组织与演示数据，可直接体验全部页面；合成数据与真实数据通过 `data_origin` / 系统设置区分。
- 真实数据均为只读接入或通过离线 bundle 显式导入，任何真实数据、凭据、数据库文件都不得提交到 Git（`.gitignore` 已忽略 `seed-reference/`、`.env*`、`backend/data/`、`*.db` 等）。
- 环境变量模板见 [env.example](../env.example)；默认值以 `backend/app/config.py` 为准。

## 8. 测试与门禁

```powershell
cd backend; python -m pytest -q
cd frontend; npm run build
pwsh -NoProfile -File scripts/gate.ps1 -Level full
```

`gate.ps1` 为只读门禁，`full` 级包含：

| 检查 | 说明 |
| :--- | :--- |
| `pytest` | 后端全量合成数据测试 |
| `frontend-build` | TypeScript 类型检查 + Vite 构建 |
| `login-entry` | 登录入口静态体积与防回归检查 |
| `check-lines` | 单文件行数棘轮（页面与路由硬上限 800 行） |
| `check-hygiene` | 禁止敏感文件入库、禁止 `config.py` 外硬编码绝对路径 |
| `check-architecture` | SQLite 3.26 兼容、上游只读、实盘解析单点、安全默认值 |
| `check-pii` | 通用 PII/密钥模式扫描（配置本地敏感词表后追加词表扫描） |
| `check-forbidden` | 禁止渐变、玻璃拟态、>10px 圆角 |
| `smoke-roles` | TestClient 四角色权限隔离与路径泄漏冒烟 |
| `openapi-check` | OpenAPI 3.1 schema 生成与重复 operationId 检查 |

新增测试要求：全部使用合成数据与 `tmp_path`；不依赖真实员工姓名、订单号、实盘文件或生产服务；不写真实数据库或启停本地服务端口。
