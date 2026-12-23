# 开发协作规范（面向开发者与 AI 辅助工具）

> 技术架构、模块职责与核心业务口径见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。
> 团队 Git 分支、本地调试与生产发布流程见 [docs/COLLABORATION.md](docs/COLLABORATION.md)。
> 启动方式与环境变量见 [README.md](README.md) 与 [env.example](env.example)。

## 0. 给所有 AI 助手与开发者的硬性防呆红线（动手前必读）

1. **禁止直接在 `main` 分支开发或推送**：动手改任何文件前，必须先确认 `git branch --show-current`；如果在 `main`，先执行 `git pull origin main` 再切独立分支 `feat/<姓名简拼>-<主题>` 或 `fix/<姓名简拼>-<主题>`。**严禁 `git push origin main`、严禁 `git push --force`、严禁对已有提交执行 `git reset --hard`。**
2. **禁止范围蔓延与乱建文档**：只改本次任务明确需要的文件；严禁顺手重构无关模块；未经明确要求，严禁新建 `TODO.md / PLAN.md / SUMMARY.md / CHANGELOG.md / *-v2.md` 等杂散文档。
3. **禁止私自发版或越界改生产**：未合入 GitLab `main` 的本地代码绝不直接上传生产服务器；任何代码与脚本严禁回写上游只读目录，严禁触碰同机其他业务定时任务。
4. **禁止真实数据与凭据入库**：测试夹具与示例一律用合成数据；绝不把 `.env*`、`*.db`、`backend/data/`、`seed-reference/`、真实员工姓名、真实订单号、密钥或个人私有仓库地址提交进 Git。
5. **不跑过门禁禁止宣称完成**：提 Merge Request 前必须先通过 `scripts/gate.ps1 -Level quick`（关键改动或合并前必须通过 `-Level full`），并在汇报中列出实际执行的命令与退出结果。

## 1. 开发流程

- `main` 分支受 GitLab 保护（禁止直推与强推），始终保持可运行（`pytest` + `npm run build` 通过）；所有改动通过功能分支 + Merge Request 合并，合并流程详看 [docs/COLLABORATION.md](docs/COLLABORATION.md)。
- 建议小步提交；提交信息使用 `type(scope): 中文摘要`（如 `feat(pallet): 新增周转金额加权`）。
- 提交前用 `git status` 自检，禁止提交 `seed-reference/`、`backend/data/`、`.env*`、`*.db`、`node_modules/`、`frontend/dist/` 与日志缓存。

## 2. 数据与安全

- 仓库与测试夹具只允许使用**合成数据**；真实员工姓名、订单号、实盘 Excel、数据库快照与生产凭据不得进入 Git。
- 上游数据目录（实盘快照、自动化产出、数仓文件）一律**只读接入**，不得回写。
- 钉钉默认 `DINGTALK_DRY_RUN=true`；快捷登录默认 `DEV_QUICK_LOGIN=false`，仅本地启动脚本显式开启。
- 生产模式接口不得返回默认密码、个人凭据或服务器路径；非管理员接口不得泄漏服务器文件路径。
- 密码使用 PBKDF2-SHA256 加盐存储；新账号强制首次登录改密。

## 3. 口径与实现单点

- 月度死库计提算法只允许在 `backend/app/services/provisioning.py` 实现一处，前端只展示、不重算。
- 三大实盘源的解析只允许在 `backend/app/services/real_data_ingestor.py`（Hermes 生产格式兼容在 `real_snapshot_hermes.py`）。
- 环境变量读取与默认值只允许集中在 `backend/app/config.py`；业务代码禁止硬编码绝对路径或写死敏感文件路径。
- SQLite 需兼容 3.26：禁止 `NULLS LAST/FIRST`、`RETURNING`、`FILTER` 等高版本语法。
- 数据权限统一走 `backend/app/scope.py` 的 `resolve_data_scope`，前端隐藏不能替代服务端裁剪。

## 4. 前端视觉红线

- 纯白主画布 `#ffffff` + 浅暖灰侧栏 `#f7f7f9`，`1px #e8eaef` 极细描边，表格去竖线。
- 主色 Mixpanel 靛紫 `#5c4ce6` 纯平无渐变；卡片圆角上限 `10px`。
- 数字 `tabular-nums` 右对齐；状态色只表达语义且必须配文字，对比度 ≥ 4.5:1。
- 禁用线性/径向/锥形渐变、玻璃拟态、装饰性动效与数据格 emoji。
- 数据页保持「红线总览 → 异常排行 → 明细派单」三段式，并补齐 Loading / Empty / Error / 数据新鲜度四态。
- 设计令牌只能引用 `frontend/src/styles/tokens.css`，不写魔法值。

## 5. 交付门禁

```powershell
cd backend; python -m pytest -q
cd frontend; npm run build
pwsh -NoProfile -File scripts/gate.ps1 -Level full
```

开发中至少运行 `-Level quick`（pytest、构建、行数棘轮、卫生检查、架构红线），合并前运行 `-Level full`（追加 PII 扫描、禁用样式、四角色冒烟、OpenAPI 检查）。门禁脚本严格只读、无副作用。

| 红线 | 拦截脚本 |
| :--- | :--- |
| 禁止敏感文件入库 & 禁止硬编码绝对路径 | `scripts/gate/check_hygiene.py` |
| SQLite 3.26 兼容 / 上游只读 / 解析单点 / 安全默认值 | `scripts/gate/check_architecture.py` |
| 文件行数上限（页面与路由 ≤ 800 行） | `scripts/gate/check_lines.py` |
| 通用 PII 与密钥模式 | `scripts/gate/check_pii.py` |
| 渐变 / 玻璃拟态 / 大圆角 | `scripts/gate/check_forbidden.py` |
| 四角色权限隔离 | `scripts/gate/smoke_roles.py` |
| OpenAPI 契约 | `scripts/gate/export_openapi.py` |
