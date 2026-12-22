# 网申准备 Skill：安装、试跑和升级

[网申准备 Skill](../skills/prepare-application/SKILL.md) 在 Agent 里工作，不是 JobTrack 看板里的按钮。它帮你读 JD、用自己的经历准备简历和可粘贴字段、检查实际附件；**本人填表和提交**。收到同岗确认后，Skill 给出实际日期与版本的登记建议，由本人写进看板；材料和回执留在私人档案。没有看板也能独立使用。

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

## 怎么同步更新？

| 你要更新什么 | 去哪里更新 | 不会被更新的东西 |
| --- | --- | --- |
| 通用 Skill 和公开说明 | 开发副本中改 `skills/prepare-application/`，按[贡献流程](../CONTRIBUTING.md)走 PR；合并后在稳定检出更新 `main` | 私人答案、简历、数据库、个人规则 |
| 个人偏好和资料 | 只改工作区里的私人规则、经历证据、方向版简历和答案库 | GitHub 上的公共 Skill 和朋友的数据 |
| 看板应用 | 在运行看板的代码目录按[升级说明](setup-and-sync.md#升级与恢复)升级；旧版单独按[备份副本迁入流程](workspace-layout.md#已有旧版-jobtrack)验证 | 这不是跨设备同步求职账本 |

合并后，在稳定检出查看状态和远端，确认是干净的 `main`，再 `git pull --ff-only origin main`。符号链接指向这个检出中的 Skill，拉取后无需再次安装；在新对话中使用新版本。GitHub 合并本身不会自动推送到电脑。旧看板可以继续用原来的数据库，没必要为了这一项 Skill 先迁移。
