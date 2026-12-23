# 小团队协作与版本管理手册（Git + 生产发布）

本文档面向本项目核心开发成员与 AI 编程助手，用最简洁的 4 步流程避免多人改代码撞车、防止误推生产或把敏感数据提交进 Git。

---

## 1. 版本管理铁律（记住 4 步即可）

`main` 分支是**唯一可发布的稳定基线**，已在 GitLab 开启分支保护：**禁止直接 `git push origin main`，禁止 `force push`**。任何改动必须走「个人分支 → Merge Request → 合并进 `main`」。

### 日常开发 4 步流

```bash
# 第 1 步：开工前永远先切回 main 并拉取队友最新代码
git checkout main
git pull origin main

# 第 2 步：建自己的小分支（命名：feat/<姓名简拼>-<主题> 或 fix/<姓名简拼>-<主题>）
git checkout -b feat/czj-loss-export

# 第 3 步：改代码 + 跑本地门禁（零失败才允许提交）
pwsh -NoProfile -File scripts/gate.ps1 -Level quick
git status
git add <本次改动文件>
git commit -m "feat(losses): 新增已发货亏损表导出"

# 第 4 步：推自己的分支上 GitLab，打开页面点 Create Merge Request 合入 main
git push -u origin feat/czj-loss-export
```

### 提交信息规范

统一格式：`type(scope): 中文简述`

- `feat(...)`：新功能（如 `feat(pallet): 新增库龄筛选`）
- `fix(...)`：修 Bug（如 `fix(shops): 修复30日毛利率排序空值`）
- `docs(...)`：仅改文档
- `chore(...)` / `refactor(...)`：配置、脚本、门禁或内部整理

### 分工防冲突建议

- 开工前在小组沟通群打一声招呼（“我改货盘页 / 你改亏损页”），尽量避免两人同时改同一个前端页面或同一个后端路由文件。
- 改动尽量小步快合，**每 1–2 天合并一次 MR**，不要攒一周几十个文件才合并。

---

## 2. 本地接真实数据调试规范（绝不直接写生产库）

1. **禁止**把本地开发机直接连向生产数据库执行写入，也**禁止**把真实数据库或 Excel 提交进 Git。
2. 如需用真实业务数据联调：
   - 从生产服务器**只读拷贝**一份最新的 `workbench.db`（或 `latest_bundle.jsonl.gz`）放到本地 `backend/data/`（已被 `.gitignore` 忽略）。
   - 本地启动时保持 `DEV_QUICK_LOGIN=true`（允许快速切经理/主管/运营视角验证权限）和 **`DINGTALK_DRY_RUN=true`**（钉钉沙盒，绝不会误发给真实同事）。
3. 如使用 AI 编程助手协助调试，**禁止让 AI 读取或把真实员工姓名、真实订单号、密钥写入测试用例或源码**，测试夹具一律使用合成数据。

---

## 3. 生产发布与运维红线

1. **只从 GitLab `main` 发布**：严禁把本地尚未合入 `main` 的代码直接传上服务器。
2. **发版前群内告知**：发布前在小组群通知一声“准备发工作台”，避免两人同时部署互相覆盖。
3. **发版前必过完整门禁**：在最新 `main` 上执行 `pwsh -NoProfile -File scripts/gate.ps1 -Level full`，确认 `pytest`、`npm run build`、四角色权限冒烟、SQLite 3.26 架构门禁全部通过。
4. **严格隔离生产边界**：
   - 只允许操作工作台自身部署目录，**严禁触碰同服务器上的其他自动化项目、定时任务及上游只读源数据**。
   - 所有真实凭据、钉钉应用密钥、表格文档节点 ID（如 `CLEARANCE_NODE_ID`、`HERMES_PLM_GROUP_OWNER_FALLBACK` 等）**只维护在服务器 `/etc/business-loop-workbench/app.env`**，绝不写入 Git 代码。
   - 替换代码或文件前必须先对旧版 `backend/app`、`frontend/dist` 与 `workbench.db` 做时间戳备份，确保 1 分钟内可回滚。
   - 保持部署目录与数据目录的文件属主为业务运行账号（`lxc:lxc`），避免因 `root` 属主导致后台定时同步失败。
5. **发版后最小复验**：重启服务后确认 `systemctl is-active` 正常、首页 HTTP 200、`/api/auth/dev-users` 返回 `enabled=false`、核心页面与新功能正常，并在小组群同步“已发布 + 对应提交号”。

---

## 4. Git 新手常见翻车急救

| 遇到的情况 | 一条命令解决 |
| :--- | :--- |
| **忘了切分支，直接在 `main` 上改了代码（还没 commit）** | 直接运行 `git checkout -b fix/我的改动`，会把改动原封不动带到新分支，再正常 commit 和 push 即可。 |
| **在 `main` 上不小心本地 commit 了（push 被拒）** | 运行 `git checkout -b fix/我的改动` 保存提交，然后 `git checkout main && git reset --hard origin/main` 让本地 `main` 对齐远端。 |
| **改乱了某个文件想还原到改动前** | 运行 `git restore <文件路径>`（仅丢弃该文件未提交修改）。 |
| **提 MR 时 GitLab 提示和 `main` 有冲突** | 切回自己分支执行 `git fetch origin && git merge origin/main`，解完冲突跑过门禁再 `git push`。 |
| **严禁使用的危险命令** | 严禁对共享分支执行 `git push --force`；未确认前严禁 `git clean -fd`。 |
