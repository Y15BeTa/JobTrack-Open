# 网申准备 Skill：安装、试跑和升级

[网申准备 Skill](../skills/prepare-application/SKILL.md) 在 Agent 里工作，不是 JobTrack 看板里的按钮。它帮你读 JD、用自己的经历准备简历和可粘贴字段、检查实际附件。**默认由本人填表和提交**；在私人规则里明确授权后，也可以自动填表、提交并把确认写回本机 JobTrack。提交后记录实际日期、实际版本与回执；材料和回执留在私人档案。没有看板也能独立使用。

## 先用虚构岗位试一次

打开[虚构岗位练习](../examples/workspace/README.md#试跑网申准备-skill)，不给 Agent 真实资料，也不打开招聘网站。先产出准备卡；正式使用时，只向 Agent 提供完成当次任务必需的资料。资料不随 Git 推送，不代表云端 Agent 不会接收读取到的输入；请先确认所用 Agent 的数据设置，能用脱敏摘录就不用整份档案。

## 安装到 Codex

**不安装也能试用：** 在 Codex 打开你自己的工作区，在对话中附上公开仓库里的 `skills/prepare-application/SKILL.md`，请它按文件执行。下面的安装方式适合想用 `$prepare-application` 直接唤起的情况。只想在一个工作区启用时，把下面的 `skills_dir` 改为该工作区根目录下的 `.agents/skills`，并在该根目录开启会话。

**macOS / Linux：** 在只跟踪公开 `main` 的 `JobTrack-Open` 检出目录执行。确认当前分支是 `main`，且下面的源文件已存在。若你也维护项目，建议另 clone 一份稳定检出给日常 Agent，用另一份工作副本开发，避免切到未评审的分支就改变日常 Skill。

```sh
source_dir="$(pwd -P)/skills/prepare-application"
skills_dir="$HOME/.agents/skills"
target="$skills_dir/prepare-application"
if [ "$(git branch --show-current)" != main ] || [ ! -f "$source_dir/SKILL.md" ]; then
  printf '%s\n' '请先进入已包含 Skill 的 JobTrack-Open main 检出目录。' >&2
elif [ -e "$target" ] || [ -L "$target" ]; then
  printf '%s\n' '已存在同名 Skill。先核对旧安装，不覆盖。' >&2
else
  mkdir -p "$skills_dir" && ln -s "$source_dir" "$target"
fi
```

在新对话中试 `$prepare-application`。若入口未出现，重启 Codex 再试。其他系统或客户端可以先附上 `SKILL.md` 使用；如果采用复制安装，拉取更新后还需要手动更新安装副本，不要覆盖你自己保留的改动。查阅 [Codex Skills 官方文档](https://developers.openai.com/codex/skills) 了解客户端的扫描位置。

## 可选：授权自动提交并写回 JobTrack

默认不自动提交。要让你不在场时也能投一批，请在自己的**私人规则**（比如私人工作区的 `AGENTS.md`，不要写进本仓库）里写明常设授权，例如：

> 我授权你为符合我的求职规则、并通过投前检查的岗位自动填表并提交，不用逐岗等我确认。一轮最多 10 家。提交有同岗确认后写本机 JobTrack。遇到资格不明、缺少当次声明或验证码，就跳过该岗告诉我。

授权范围以你写下的岗位类型、数量和期限为准。公开仓库不替任何人预设自动提交同意。授权只免掉逐岗确认，不会免掉检查：资格、毕业/到岗时间、地点或必要声明有一项不明，简历或最终附件没过检查，就停这一个岗位，记下原因，继续处理其他岗位。在哪里、哪个面试站点投，以及是否接受某个城市，是你的私人偏好，不属于通用规则。

Skill 会在你已登录的浏览器里按已确认的答案填表。**有证据支持的可填项都填，不只填必填项**：能「添加」的教育、工作/实习、项目经历逐条加上，教育从最高学历起、全部列出。每份自动投递都在私人档案留下 JD 快照、准备卡、最终 PDF 和 SHA-256、回执，并给出一份可抽查清单；你抽查发现错误时，据实修正并告诉你。自动投递完成后，Skill 会提醒你抽查字段级填写日志（每格最终值、来源、选择理由、异常和待人工项）。你发现填写错误或偏好有变化，回复它：它会把更正追加到记录（保留原提交值），并更新对应的私人偏好、答案库或检查表，避免下一单重复；通用经验可以再提公开 Skill 的修改。复查节奏也是你的私人偏好：可以选投一单就看、每 5 单看一次，或者连续投完 10 单后统一抽查。若只授权一批而没有要求逐单看，Skill 会连续完成并在批末统一提醒，不会为了「请你复查」逐单停下来等回复。

### 通用规则和个人偏好分开

| 规则 | 存放位置 |
| --- | --- |
| 有证据的可填项全填，不只是必填项；可「添加」的教育、工作/实习、项目经历逐条补齐；教育从最高学历起全部列出；不编造；检查最终文件；同岗回执；记录实际提交版本。 | 公开 Skill，全体使用者通用。 |
| 是否允许自动提交、每批数量；目标城市和 base；面试站点优先级；可投岗位方向；资格边界；材料与档案的私人位置。 | 你的私人规则和资料，不进公开仓库。 |

换一个人使用，只需换自己的私人规则和材料，Skill 不用改。

### 如何写回本机 JobTrack

JobTrack 在本机运行（默认 `http://127.0.0.1:8000`；改了端口就按实际）。用**工作台 API**，不要直接改 SQLite：

1. `GET /api/workspace/data`，在 `jobs` 里找到目标 `id`，记下 `revision` 和 `data`。回传前只保留 `schemas.jobs` 的字段——`recorded_date`、`parent_id` 等派生字段不要传。
2. 把 `data.status` 改为 `已投`，`data.application_date` 改为实际提交日期，`data.resume` 改为实际提交的文件名；可把回执摘要追加到 `note` 或 `progress`。然后 POST `/api/workspace/save/jobs`：

   ```json
   {"id": 123, "revision": "<刚读到的 revision>", "data": {…}}
   ```

   请求头带 `Content-Type: application/json` 和 `X-JobTrack-Request: workspace`。返回 409 说明记录已变，重读再改。
3. 再 POST `/api/workspace/round/save`，请求头同上，新增一条投递轮次，例如：

   ```json
   {"data": {"job_id": 123, "occurred_on": "2026-12-22", "stage": "投递", "result": "已参加", "note": "自动投递：<简短回执>", "source": "<确认页/回执来源>"}}
   ```

4. 再 `GET /api/workspace/data`，核对状态、日期、简历文件名和新轮次都在。

若 JobTrack 没开或写回失败：把「待写 JobTrack」记进私人档案并告诉用户，不要假称已经写入，也不要用过期 revision 覆盖。以上写回也只有在你明确授权时才做。

## 怎么同步更新？

| 你要更新什么 | 去哪里更新 | 不会被更新的东西 |
| --- | --- | --- |
| 通用 Skill 和公开说明 | 开发副本中改 `skills/prepare-application/`，按[贡献流程](../CONTRIBUTING.md)走 PR；合并后在稳定检出更新 `main` | 私人答案、简历、数据库、个人规则 |
| 个人偏好和资料 | 只改工作区里的私人规则、经历证据、方向版简历和答案库 | GitHub 上的公共 Skill 和朋友的数据 |
| 看板应用 | 在运行看板的代码目录按[升级说明](setup-and-sync.md#升级与恢复)升级；旧版单独按[备份副本迁入流程](workspace-layout.md#已有旧版-jobtrack)验证 | 这不是跨设备同步求职账本 |

合并后，在稳定检出查看状态和远端，确认是干净的 `main`，再 `git pull --ff-only origin main`。符号链接指向这个检出中的 Skill，拉取后无需再次安装；在新对话中使用新版本。GitHub 合并本身不会自动推送到电脑。旧看板可以继续用原来的数据库，没必要为了这一项 Skill 先迁移。
