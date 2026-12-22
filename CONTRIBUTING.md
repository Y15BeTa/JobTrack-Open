# JobTrack 更新与发布流程

以后每次更新先来这里：**选目录 → 建分支 → 审查待公开内容 → 推分支 → PR → 合并或发版。** 只维护一套公开代码；每位使用者独立保存自己的资料、库和配置。

## 1. 这次更新放哪里？

| 改了什么 | 放到哪里 | 一起更新什么 |
| --- | --- | --- |
| 看板、筛选、详情或表单 | `templates/`、`static/` | 改行为时补 `tests/`；用户操作变化写进 README 或 `docs/`。 |
| 投递状态、轮次、API、数据库结构 | `app.py`、`src/workspace.py`、`src/store/` | 更新 `requirements/requirements.yaml`、离线测试。迁移必须用合成旧库验证数据保留、重复启动和备份恢复。 |
| 数据源、同步、去重、书签导入 | `src/crawler/`、`src/scheduler/`、`src/store/` 或 `extension/` | 有新配置字段就改 `config.example.yaml`；`docs/setup-and-sync.md` 记接入、限制与验证状态；用合成数据测试。 |
| 通用 Agent 指导：读 JD、定制简历、网申准备、归档 | `skills/<skill-name>/SKILL.md` | 写清输入、输出、权限确认点；用虚构岗位演练，安装与升级有变化时更新[使用指南](docs/agent-workflow.md)。不复制个人规则、答案库或历史聊天。 |
| 空目录模板、虚构岗位和示例资料 | `examples/workspace/` | 用 README 解释生命周期。示例从零编写，用文本模板演示；不用真实简历、原始公告快照或真实回执。 |
| 安装、部署、适配、升级 | `README.md`、`docs/setup-and-sync.md`、`tools/` | 依赖变化更新 `requirements.txt`；CI 变化放 `.github/workflows/`。注明实际跑过的平台。 |
| 真实投递记录、附件、答案、回执、凭据、本机日志 | **不进公开仓库** | 留在各自的本机 `data/`、私有配置或仓库外的求职档案。公开 PR、Issue、Release 也不上传。 |

公开 README 的界面截图放 `docs/images/`（仅 `.png`），必须用虚构示例数据，并在提交前确认没有真实岗位、姓名、联系方式或登录态。`tools/check_public_tree.py` 会检查路径和 PNG 文件头；它只是辅助检查，不能代替上面的隐私复核。

**分支按目的拆，不按目录机械拆。** 例如新增一种同步来源，代码、示例配置、接入文档和测试应放在同一个 PR；只改 Skill 时不用连带搬动看板。拿不准先判断：是实现、指导、演示，还是个人产物？个人产物不 push。

## 2. 日常更新：只在公开版检出目录操作

下面命令面向有推送权限的维护者，需要公开仓库已经有 `main`。如果没有推送权限，从公开仓库 fork，再向上游 `main` 提 PR。**第一次发布见末节。**

### 开工前：确认目标并建分支

```sh
git status --short --branch
git remote get-url --push --all origin
git fetch origin
git switch main
git pull --ff-only origin main
git switch -c docs/sync-guide
```

**前两步先停下来检查**：远端必须是你预期的公开仓库（或自己的 fork），且不应有要保留的未提交工作。如果不对，先停，不换旧仓库的 remote，不从旧私人分支创建公开分支。示例分支 `docs/sync-guide` 按内容换成 `feat/…`、`fix/…`、`skills/…` 或 `docs/…`。

### 修改后：只暂存复核过的文件

下面是「只更新同步指南」的例子。按本次实际路径修改 `git add --`，不要在私人工作目录用 `git add .` 或整目录复制。

```sh
git add -- docs/setup-and-sync.md
git diff --cached --name-status
git diff --cached --check
git diff --cached
python tools/check_public_tree.py
python -m pytest tests/ -m offline
```

- 查看暂存内容，不只看文件名。私有链接、姓名联系方式、账户信息、登录态、绝对本机路径、原始抓取结果和个人截图都不应出现在公开内容中。
- `check_public_tree.py` 检查 Git index 中的文件；不能证明已暂存文件没有一切隐私，也看不到已经删除的中间提交。测试通过不等于真实外部来源验证过；PR 里分别标注。
- 仍有未暂存的代码变更时，不要用本次工作树测试结果替未包含这些变更的提交背书；先整理改动范围，或在干净副本验证。

### 复核后：提交、审查即将推送的历史，再推功能分支

```sh
git commit -m "docs: clarify source sync setup"
git log --format=full origin/main..HEAD
git log -p origin/main..HEAD
git remote get-url --push --all origin
```

看完**所有将公开的提交、差异及署名**再执行下面这一条。即使某个文件后来被删除，也要复核它是否曾出现在中间提交。发现问题就停，不先发 PR 再清理。

```sh
git push -u origin docs/sync-guide
```

在 GitHub 开以 `main` 为目标的 PR，填写仓库提供的模板。公共功能分支本身也是公开的，**不要把 PR 或 CI 当成推送之前的隐私检查**。等 Linux、macOS 和 Windows 的检查通过，并完成必要的 review 后再合并。不要为绕过检查而直推 `main`。

## 3. 合并还是发版？

- 文档、小修复、兼容功能：合并 `main` 即可；朋友按[升级指南](docs/setup-and-sync.md#升级与恢复)更新。
- 需要用户配合升级的变化：例如修改数据库结构、默认配置或同步行为，合并后用经审核的 `main` 提交打版本标签并发 GitHub Release。说明变更、兼容性、是否先备份、如何升级与恢复、验证了哪些平台和来源。发源码与公开产物，不上传本机打包目录。
- 如果个人内容已经意外公开，停止继续推送或复制；凭据应立即撤销或轮换。只在新提交里删除内容，不能消除已公开的历史。不在公开 Issue 贴泄露内容。

## 首次发布（只做一次）

空仓没有 `main`，此时不能先开对 `main` 的 PR。维护者先确认发布形式（已授权开源发布，或明确标记为许可证待定的公开源码预览）、公开署名、目标仓库和实际发布清单；从干净的公开候选版完成同样的暂存、隐私检查和离线测试。经授权再提交并首推 `main`，核对默认分支、CI 与文件范围。确认检查工作后，配置 `main` 的 PR／必需检查规则；此后使用日常更新流程。旧私人仓库、分支和历史都不导入。
