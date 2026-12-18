# Git 与分支管理落地

## 变更
新增 CONTRIBUTING.md（分支/提交/PR/日志/hooks 规范，单人适配）、PR 模板扩充、Issue 模板（任务/Bug）、logs/ 目录与本日志、scripts/new_log.py 日志生成脚本、.githooks/commit-msg 与 pre-push；仓库开启合并后自动删除分支。

## 影响
只新增规范与工具文件，不改业务代码、README 与现有 CI。分支保护维持现状：要求 PR 与 backend/frontend 检查、禁止 force push/删除 main、管理员可绕过、评审数 0。

## 验证
PR CI 四项结果见 PR 页面；hooks 与 new_log.py 在本地以样例输入验证（标题格式、分支名、日志生成与防覆盖）。

## 规范建议
CI 层面的 PR 标题/分支名/日志校验 workflow 因当前凭据缺 workflow scope 未随本 PR 提交，文件已备好，待授权后经 GitHub 网页添加。
