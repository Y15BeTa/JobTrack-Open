# JobTrack · 本地求职工作台

**从发现一条招聘线索，到查回自己当时投的是哪份简历。** JobTrack 把岗位、公司、来源和投递进度放在一个本地看板里；简历、网申素材和回执仍由你自己保管。大家共享代码和更新，不共享求职数据。

[快速开始](#快速开始) · [网申准备 Skill](docs/agent-workflow.md) · [完整示例](examples/workspace/README.md) · [代码与私人资料怎么放](docs/workspace-layout.md) · [配置与升级](docs/setup-and-sync.md) · [贡献和发版](CONTRIBUTING.md)

## 一条岗位怎么走完

| 阶段 | 在 JobTrack 做什么 | 在看板外做什么 |
| --- | --- | --- |
| **找机会** | 手工新增，或从「汇总招聘」筛选、收集到「我的机会」；配置后可选飞书或牛客同步 | 阅读和核对官网原始公告；自己的书签也可选择接入 |
| **准备** | 记录资格、截止日、申请链接、下一步和简历版本 | 用自己的经历证据改逐岗简历、准备网申字段；可用[网申准备 Skill](docs/agent-workflow.md)辅助 |
| **投递** | 确认提交后再登记实际投递日期和状态 | 本人在招聘网站核对表单和附件、点击提交；在私人规则中明确授权时，也可由 Skill 自动提交并写回 JobTrack。把回执及实际使用的简历副本留在自己的档案 |
| **跟进** | 记录笔试、测评、AI 面试和人工面试轮次；按截止日、投后状态和关注程度查看 | 准备面试、整理复盘；从岗位记录回查材料版本 |

## 首版包含什么？

- **看板**：机会、公司、来源、分类、筛选、状态与轮次；支持查看编辑历史、工作台 JSON 导出和完整 SQLite 备份。
- **可选同步**：在本机配置来源后拉取招聘公告；收集和更新公告时保留人工填写的投递状态与备注。同步的是公告，不是你的投递账本。首次启动不需要来源账号或 AI key。
- **网申准备 Skill**：在 Agent 里从 JD 和真实经历生成逐岗简历草稿、待核实字段及投前清单；有回执再核对实际投递版本。默认由本人提交；在私人规则里明确授权后，可自动填表、提交并写回本地 JobTrack。可单独使用，不必升级旧看板。
- **工作流与文件模板**：用一条虚构岗位说明如何组织 JD、经历证据、方向版简历、逐岗版本和回执。文档可以单独使用，不必安装看板。

**看板本身不会自动投递：** 看板内没有 AI 草稿审核、自动填表或提交按钮，也没有邮件和多设备账本同步。Skill 在 Agent 里运行、需单独调用；只有私人规则明确授权时才自动提交并写回本地 JobTrack。

## 快速开始

准备 Git 和 Python 3.12。从想要存放代码的本地目录执行：

```sh
git clone https://github.com/Y15BeTa/JobTrack-Open.git
cd JobTrack-Open
```

<details open>
<summary>macOS / Linux</summary>

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python tools/start_local.py
```

</details>

<details>
<summary>Windows PowerShell</summary>

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tools/start_local.py
```

</details>

打开 `http://127.0.0.1:18728/workspace` → **＋ 新增机会**。首次启动创建空数据库，不要求你先填配置；用 **Ctrl+C** 停止。应用供单用户在本机使用，不要把你的工作台直接暴露到公网。

## GitHub 和你的本机各保管什么？

- **GitHub 公开仓库**：代码、测试、通用 Skill、公共文档、配置样板和虚构示例。
- **本地 `JobTrack-Open/`**：从 GitHub 克隆的代码。更新在这里 `pull`；贡献改动也只从这个干净的检出目录走分支和 PR。默认的 `data/`、`config.local.yaml` 已被 Git 忽略，不应强制添加到公开提交。
- **本地私人求职档案**：和代码目录分开。这里放真实简历、证据、网申答案、逐岗材料及回执；也可把 SQLite 和配置移到仓库之外。已有 JobTrack 的用户不要替换旧仓库 remote 或复制旧 Git 历史，按[备份副本迁入流程](docs/workspace-layout.md#已有旧版-jobtrack)操作。

> 版本状态：公开源码预览，项目许可证尚未确定。
