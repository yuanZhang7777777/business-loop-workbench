# 经营闭环工作台（v1.0）

面向跨境电商事业部的经营分析、库存与月度计提、自动化调价追踪、亏损订单归因与整改待办闭环工作台，支持经理 / 主管 / 运营三层权限。

## 文档

- [docs/COLLABORATION.md](docs/COLLABORATION.md)：小团队 Git 分支流、Merge Request 规范、本地真实数据沙盒调试与生产发布红线
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)：系统架构、模块职责、数据模型、核心业务口径、API 概览、前端规范与门禁说明
- [AGENTS.md](AGENTS.md)：开发协作规范与工程红线（开发者与 AI 辅助工具通用，开工必读）
- [env.example](env.example)：环境变量模板

## 技术栈

- **后端**：Python 3.12 + FastAPI + SQLAlchemy 2.0 + SQLite WAL（本地开发）/ PostgreSQL 16（生产）+ openpyxl
- **前端**：React 19 + TypeScript + Vite + TanStack Query + Ant Design 5

## 目录结构

```text
backend/
  app/            FastAPI 应用（routers / services / models / config / 权限）
  tests/          pytest 合成数据测试
frontend/
  src/            React SPA（pages / components / api / types / styles）
  public/         员工帮助页
scripts/
  gate.ps1        仓库级只读门禁
  gate/           各项确定性检查脚本
  ops/            定时同步与外发脚本模板
  tools/          只读工具脚本
docs/
  ARCHITECTURE.md 技术架构说明
  COLLABORATION.md 团队协作、Git 分支与发布手册
.gitlab/
  merge_request_templates/ Merge Request 合并自检模板
```

## 本地快速开始（开箱即用）

仓库不含任何真实业务数据、数据库或凭据。首次空库启动会自动初始化**合成组织树与演示数据**；外部实盘源与自动化目录未配置时自动降级展示。

### 1. 安装依赖

```powershell
# 后端（建议 Python 3.12 虚拟环境）
python -m pip install -r backend/requirements.txt

# 前端（Node.js 22）
Push-Location frontend
npm install --no-package-lock
Pop-Location
```

### 2. 启动

**方式 A（Windows 一键启动）**：双击根目录 `双击启动工作台.bat`，或运行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-local.ps1
```

**方式 B（手动分别启动）**：

```powershell
# 终端 1：后端（0.0.0.0:18092）
cd backend
$env:DEV_QUICK_LOGIN = "true"
$env:DINGTALK_DRY_RUN = "true"
python -m uvicorn app.main:app --host 0.0.0.0 --port 18092 --reload --reload-dir app

# 终端 2：前端（127.0.0.1:5174）
cd frontend
npm run dev
```

打开 <http://127.0.0.1:5174>（API 文档 <http://127.0.0.1:18092/docs>）。本地启动脚本会开启快捷登录与钉钉沙盒；合成演示账号初始密码为 `Hz123456`，登录页支持一键切换角色。**生产环境务必保持 `DEV_QUICK_LOGIN=false`，并显式设置 `INITIAL_SEED_PASSWORD`。**

## 环境变量

模板见 [env.example](env.example)。应用**不会**自动读取 `.env` 文件（卫生门禁也禁止追踪 `.env*`），请通过 shell、部署环境或启动脚本注入变量。

- 上游输入目录由 `backend/app/config.py` 中的环境变量指定，默认值只出现在该文件。
- 清仓台账：`CLEARANCE_NODE_ID`、`CLEARANCE_SHEET_ID`、`DWS_BIN`；历史行动单链接映射：`ACTION_LEGACY_ENTRY_ID`、`ACTION_LEGACY_DOC_ID`、`ACTION_NODE_ID`；未配置时使用合成占位标识。
- 过渡负责人：`HERMES_TRANSITION_OWNERS`；组别归属优先读取 `group1_shop_daily/department_owner_map.csv`，缺失组别可通过 `HERMES_PLM_GROUP_OWNER_FALLBACK`（`组名=姓名` 或 JSON 映射）在生产环境按需补齐。
- 钉钉默认 `DINGTALK_DRY_RUN=true`（沙盒不外发）。

## 接入真实数据（只读，可选）

- **三大实盘快照**：配置 `REPRICE_TRACKING_DIR`、`BIG_GOODS_EXEC_ROOT`、`UNSHIPPED_DELIVERY_ROOT` 指向只读输出目录。
- **Hermes 自动化回执**：配置 `HERMES_AUTOMATION_ROOT`（或回退 `HERMES_PROJECTS_ROOT/output`）。
- **真实数仓包**：将离线包放到 `backend/data/hermes_sync/latest_bundle.jsonl.gz`，或由系统管理员在管理后台「数据同步哨兵」导入；抽取、对账与入库命令见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) §4.4。
- 所有外部数据均为**只读接入，绝不回写上游目录**；真实数据只能存放在 `backend/data/` 等被 `.gitignore` 忽略的目录，禁止提交到 Git。

## 测试与门禁

```powershell
cd backend
python -m pytest -q

cd ..\frontend
npm run build

cd ..
pwsh -NoProfile -File scripts\gate.ps1 -Level full
```

`full` 门禁覆盖：pytest、前端构建、行数棘轮、卫生检查、架构红线、PII 扫描、禁用样式、四角色冒烟（44/44）与 OpenAPI 校验。未配置本地敏感词表时 PII 扫描仅执行通用模式并给出 WARN。

## 数据与安全说明

- 仓库不包含真实员工与组织名单、订单与实盘数据、数据库快照、凭据、日志或构建产物。
- 生产绝对路径已改为相对路径或环境变量默认值；外部文档节点与工作表 ID 使用合成占位或环境变量；人员兜底映射留空。
- 钉钉默认 sandbox（`DINGTALK_DRY_RUN=true`），本地默认关闭快捷登录（`DEV_QUICK_LOGIN=false`）。
