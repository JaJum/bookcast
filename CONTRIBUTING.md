# bookcast 协作与 Git 规范

单人项目版规范，参考 666Dean/fde-reference-materials 的协作流程并按 bookcast 实际结构适配。目标：改动可追溯、main 始终可发布、流程不把自己锁死。

## 分支

- 所有改动从 `main` 建任务分支，不直接推 `main`（管理员紧急修复除外，事后补日志说明）。
- 分支名：`类型/范围-英文短名`，例如 `feat/backend-storyboard`、`fix/frontend-dark-contrast`、`chore/ci-cache`。
- 类型：`feat`、`fix`、`docs`、`test`、`refactor`、`chore`、`ci`。
- 范围：`backend`、`frontend`、`docs`、`ci`、`multi`（跨范围）。
- 一个分支只解决一个明确问题；合并后分支自动删除（仓库已开启 delete branch on merge）。

```bash
git switch main
git pull --ff-only origin main
git switch -c feat/backend-example
```

## 提交与 PR 标题

格式：`类型(范围): 具体结果`，例如 `feat(backend): 分镜提示词按句生成`、`fix(frontend): 修复暗色模式对比度`。
PR 标题与 squash 合并提交标题保持同一格式。关联 issue 用 `Closes #编号` / `Refs #编号` 写在 PR 正文。

## 变更日志

每次 PR 在 `logs/` 新增一份日志，文件名 `YYYY-MM-DD-英文短名.md`，四节固定：**变更、影响、验证、规范建议**（无建议写“无”）。
验证一节只写实际执行过的步骤与结果，未验证项如实标注，不把没跑的测试写成通过。
用脚本生成模板：

```bash
python scripts/new_log.py --task example-task
```

纯错别字、纯格式化等无行为变化的改动可以不写日志，在 PR 正文说明即可。

## 本地 hooks（一次性启用）

```bash
git config --local core.hooksPath .githooks
```

- `commit-msg`：校验提交标题格式（Merge/Revert 提交放行）。
- `pre-push`：校验分支名格式，并拦截直推 `main`。
- 紧急情况可用 `git push --no-verify` 绕过，事后补日志。

## PR 与合并

1. 按 PR 模板写清目标、影响范围、验证、风险与回退、日志路径；界面改动附截图。
2. CI 四项（backend / frontend / windows-worker / docker）全绿再合并；分支保护已要求 backend、frontend 通过。
3. 单人仓库不设强制评审（required approving reviews = 0），自己核对 Files changed 后 **Squash and merge**。
4. 合并后切回 `main` 并 `git pull --ff-only`；发现回归新开修复 PR 并补日志，不改写已合并历史。

## 分支保护现状（main）

- 要求 PR 合并、要求 backend/frontend 检查通过且分支与 main 同步（strict）。
- 禁止 force push、禁止删除 main。
- 管理员可绕过（enforce_admins 关闭）：保留紧急直推通道，日常请走 PR。
