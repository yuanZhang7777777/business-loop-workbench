## 本次改动说明

- **变更目的**：（一句话说明修什么 Bug 或加什么功能）
- **涉及模块**：（前端页面 / 后端接口 / 运维脚本）

## 合入前必检清单

- [ ] 本次改动位于独立功能分支（`feat/*` 或 `fix/*`），未直接修改或强推 `main`
- [ ] 已在本地通过门禁：`pwsh -NoProfile -File scripts/gate.ps1 -Level quick`（涉及权限、口径、发布或跨模块改动已通过 `-Level full`）
- [ ] `git status` 已自检：未提交 `.env*`、`*.db`、`backend/data/`、`seed-reference/`、真实员工姓名、订单号或生产凭据
- [ ] 是否需同步补充服务器 `/etc/business-loop-workbench/app.env` 环境变量：（否 / 是，变量名：___）
- [ ] 合并后是否需要发布到生产服务器：（否 / 是，发布前需在小组群通知并先备份旧版）
