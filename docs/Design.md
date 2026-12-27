# Mindform 设计

版本 0.1（MVP）。本文说明 `MindformSpec.md` 在这个仓库里的具体实现。

## 组成

| 部分 | 位置 | 说明 |
|---|---|---|
| boot 工具 | `mindform` | 宿主机上的命令行工具。建立本体、写设置、启停容器、与 Mindform 对话。只用 Python 标准库和 Docker。 |
| 启动器 | `system/launcher.py` | 容器的入口进程。持有单例锁，检查并启动内核，在内核无法启动时回滚。只用 Python 标准库。 |
| 控制台 | `system/console.py` | 一个 Patchbay 节点，主人通过它在终端与 Mindform 对话。 |
| 本体模板 | `body/` | 新本体的初始内容：内核、模块、信条文档的骨架、出厂的形象 `look/`，以及手册 `CLAUDE.template.md`（建立本体时写成 `CLAUDE.md`）。不带身体。 |
| MindKit | `mindkit/` | Mindform 的身体的集合（见 `mindkit/README.md`、`docs/Embodiment.md`）。每个身体是本体一侧的模块 `mindkit/<名字>/module/`（`mindform kit add` 装进本体的 `modules/<名字>/`）和设备一侧的前端。现在只有桌宠 `pet`。 |
| 镜像 | `system/Dockerfile` | 容器镜像 `mindform:<版本>-<哈希>`（版本见仓库的 `VERSION`，哈希见“镜像”）：Python、git、Claude Code、Codex、启动器、控制台，以及一份本体代码的出厂副本（`/opt/mindform/factory`，和身体的模块 `/opt/mindform/mindkit/<名字>/module`）。入口是 `system/entry.sh`。 |
| 中继 | `system/relay/` | 自建的 Nostr 中继（`relay.py`）和它的部署（Docker Compose，Caddy 做 TLS）。Gate 的测试也用它。不在镜像里，部署在主人和 Mindform 都连得上的地方。 |
| 桌宠 | `mindkit/pet/macos/` | macOS 上的桌面应用（Swift、AppKit，用 Command Line Tools 构建，不要 Xcode），桌宠这个身体在设备一侧的前端，`pet` 模块的一张脸：一个 Patchbay 节点，画出 Mindform 的状态、话和表情，送回主人打的字和抚摸；报告她在屏幕上的哪里、让她走过去，主人允许时看一眼屏幕或摄像头。不在镜像里，在主人的电脑上构建和运行。较早的 Tauri 版已经从仓库移除。 |

启动器、控制台和出厂副本在镜像里，Mindform 改不了。本体以读写方式挂载在容器的 `/mind`。

### 镜像

GitHub Actions 在推到 main 和打 `v<版本>` 标签时，测试通过后把镜像发布到 `ghcr.io/intercordial/mindform`
（`.github/workflows/image.yml`；linux/amd64 和 linux/arm64），标签是 `sha-<提交的前 7 位>`、`<版本>` 和 `latest`，
`org.opencontainers.image.revision` 是它的提交。`mindform build` 依次试：

1. 构建所用的文件（`system/` 里进镜像的那些、`VERSION`、`.dockerignore`、`body/` 的代码、`mindkit/*/module/`）有未提交的改动：在本机构建。
2. 拉取 `sha-<HEAD>`：正是这个提交的镜像。
3. 拉取 `<版本>`：它的提交和 HEAD 之间构建所用的文件没有变化（或者这不是 git 仓库）时才用。
4. 都不行（没发布、没联网、包不公开）：在本机构建。

镜像在本机的名字是 `mindform:<版本>-<哈希>`：哈希是构建所用的文件的内容（`IMAGE_INPUTS` 里的路径下、`.dockerignore` 放进构建的文件，
加上 Dockerfile 和 `.dockerignore` 本身，不含 `__pycache__` 和 `.pyc`；每个文件按相对路径排序，取路径、是否可执行和内容）的
SHA-256 的前 12 位。同一个提交在任何克隆里、没有 git 时，名字都一样；内容变了就是新名字，和旧的并存，什么都不覆盖。
拉到的镜像标为这个名字，此后和本机构建的没有区别；这个名字已经有了时，`build` 什么都不做。`--local` 只构建，`--pull` 只拉取。
`MINDFORM_REGISTRY` 换一个仓库，为空时从不拉取。`MINDFORM_IMAGE` 代替这个名字（演练、测试），这时 `build` 每次都重新取得它。

每个本体记着自己用的镜像：`.mindform/image.json`（`name`、`id`、`since`）。boot 工具新建容器时按 ID 运行它（再有镜像占了这个名字
也不变），名字留给人看（容器的标签 `mindform.image`）。本体第一次启动时没有记录：用这份代码的镜像（没有就按上面的顺序取得），
建好容器后记下。启动工具第一次碰到一个早于记录的本体时，记下它的容器正在用的镜像 ID（有指向它的标签时用那个名字，
否则 `mindform:<版本>`），不改变容器。`start`、`restart --recreate`、`repair`、`upgrade` 的检查都用本体的镜像；它不在了时
`start` 不建容器，说明怎么办（`mindform upgrade`）。只有 `upgrade` 让本体换到这份代码的镜像（见“升级”）。
`mindform images` 列出 Mindform 的镜像（名字按内容取的，以及本体记着的、Mindform 的容器在用的）和谁在用：本体是宿主机上
Mindform 容器的本体，加上 `-C` 的那个；容器是宿主机上所有的容器。`--prune` 删掉名字按内容取的、没有本体记着、没有容器
（运行的或停着的，Mindform 的或别的）在用、也不是这份代码的镜像：删它的这些名字，和 `MINDFORM_REGISTRY` 下拉取时留下的名字；
它还有别的名字时，镜像留着。

## 本体

一个 Mindform 是一个文件夹，也是一个 git 仓库。

| 路径 | 进 git | 内容 |
|---|---|---|
| `creed/identity/` | 是 | 身份层。建立时只有 `seed.md`（初始描述，主人的话）和主人给的图 `appearance.*`；之后由 Mindform 写和整理。 |
| `creed/semantic/` | 是 | 语义记忆。 |
| `creed/procedural/` | 是 | 程序记忆。 |
| `creed/episodic/` | 是 | 情景记忆，每个 session 一页。 |
| `.claude/skills/` | 是 | skills。 |
| `CLAUDE.md` | 是 | 手册：本体如何运转。Claude Code 自动加载；Codex 底层下由内核交给它（见“Codex 底层”）。 |
| `mindform.toml` | 是 | 设置。 |
| `kernel/` | 是 | 内核。`kernel/prompts/` 是内核对 Agent 说的话的模板。 |
| `modules/<名字>/node.py` | 是 | 模块。身体（MindKit 里的，如 `modules/pet/`）也在这里，设置里带 `embodiment = true`。 |
| `look/` | 是 | 形象：`skin.json` 和它列出的图片。属于 Mindform，不属于某个身体；身体从这里读它。不是代码：升级、`repair`、回滚都不动它。 |
| `lib/patchbay.py` | 是 | Patchbay v1 的实现，内核与模块共用。 |
| `bin/pb` | 是 | Agent 操作内核的命令。 |
| `templates/duties/` | 是 | 职责的梯子的样板（见“职责的梯子”）。 |
| `workspace/` | 否 | 工作区。 |
| `.mindform/` | 否 | 运行时状态，见下。 |

`.mindform/` 的内容：

| 路径 | 内容 |
|---|---|
| `lock`、`pid` | 单例锁，和持锁启动器的 PID、主机名、启动时间。 |
| `state.json` | 是否已出生、当前 session（ID、回合数、上下文大小）、上次做梦的时间、梦的次数、当前状态、所在之处（`where`：身体和位置）。每次写入都是完整的（临时文件、`fsync`、改名、`fsync` 目录），被替换的上一版留作 `state.json.bak`。读不了的文件改名为 `state.json.broken-<时间>`，改读备份；备份也读不了时内核不启动（退出状态 78），绝不当作没出生。 |
| `letters.json` | Mindform 写给主人的信（见“身体”）。 |
| `inbox/` | 已收到、尚未交给 Agent 的信号，每个一个文件。 |
| `session/<ID>.md` | 当前 session 的身份层快照。 |
| `claude/` | Claude Code 的状态目录（`CLAUDE_CONFIG_DIR`）：会话记录等。 |
| `codex/` | Codex 的状态目录（`CODEX_HOME`，只在 Codex 底层下）：thread 的记录，和 ChatGPT 订阅的登录 `auth.json`。 |
| `codex-threads.json` | 每个 session 对应的 Codex thread：`{session ID: thread ID}`，留最近 50 个。 |
| `home/` | 容器内的 `HOME`。 |
| `secrets.env` | 密钥，每行 `NAME=value`，权限 0600。 |
| `modules/<名字>/` | 各模块自己的数据。 |
| `identity/` | 身份事件：主人的证书、要发布的事件（`publish/`）、主人签的 master 授权（`masters/`）。boot 工具写，gate 读（见“身份与 Gate”）。 |
| `social/` | 模块共用的：邀请的登记（`invites.json`，旁边是它的锁和备份）、名片（`card.json`、`avatar.png`、`cards/` 里做好的图）。gate 写，pet 读、记邀请的使用。 |
| `good/` | 上一个正常运转过的代码版本。 |
| `broken/<时间>/` | 被回滚或修复替换下来的代码版本。 |
| `base/`、`base.json` | 本体的代码来自仓库的哪个版本：那时仓库 `body/` 的副本，和版本、提交。`init`、`repair`、`upgrade` 写入。 |
| `upgrade/<时间>/` | 一次升级留下的：`report.md`、冲突文件的合并结果、模板的改动、升级前的代码（`before/`）。 |
| `notices/` | 启动器和 boot 工具留给 Mindform 的话，下次内核启动时交给它。 |
| `logs/` | `kernel.log`、各模块的日志、`turns.jsonl`（每个回合读到的消息（`prompts`）、Agent 写出的文字即它的思考（`wrote`）、用 `pb say` 说出的话（`said`）、结果）。`pb say` 以前的记录没有 `wrote`，`said` 装的是写出的全部文字，醒着时最后一段被说出。 |
| `kernel.sock` | 内核的控制接口。 |
| `alive`、`healthy` | 内核每 10 秒更新 `alive`；完成一个回合后创建 `healthy`。 |

## 进程

```
宿主机    mindform（boot 工具）
            │ docker run / exec
容器      启动器 ── 内核 ──┬── Agent（claude -p，流式输入，每个 session 一个进程）
                          ├── 模块 time
                          ├── 模块 resource
                          ├── 模块 mail
                          ├── 模块 zulip
                          ├── 模块 pet（身体）── face（在桌面上画出桌宠的程序，在容器之外）
                          └── 模块 gate ── Nostr 中继（在容器之外）
```

- 容器名是 `mindform-<名字>`，重启策略 `unless-stopped`。入口 `entry.sh` 以 root 启动，为调用者的 uid/gid 准备好用户，
  按授权写入 sudo 规则，然后降为该用户运行启动器。启动器、内核、模块和 Agent 都以该用户运行。
  调用者是 root 时用本体属主的 uid/gid（Agent 拒绝以 root 运行）；本体属于 root 时 `start` 拒绝。
- `mindform stop` 只停止容器，不删除它；下次 `start` 原样启动同一个容器，容器内的改动（安装的软件等）保留。
  授权有变化或给出 `--recreate` 时才新建容器，此时容器内的改动丢失。新容器用本体记着的镜像；`upgrade` 换了它以后，
  需要 `--recreate`（或 `upgrade --restart`）才会用上。
- 发布到宿主机的端口在新建容器时确定：`patchbay.publish`（Mindform 的节点），以及 `pet` 模块启用时的 `modules.pet.publish`
  （它的 `face_listen`）。设置与现有容器发布的端口不一致时，`start` 给出提示；需要 `--recreate` 才生效。
- **同一台宿主机上的几个 Mindform**。每个容器有自己的网络命名空间，容器里的端口互不相干；容器的标签 `mindform.home` 记着它是哪个本体的。
  - 容器名是 `[mind] container`，没有时是 `mindform-<名字>`。按这个名字找到的容器，标签指向另一个仍在的本体时，它是“foreign”：
    `start` 拒绝并说明怎么办，`stop` 不碰它，`status` 和 `doctor` 指出来，`chat` 等命令不进去。标签指向的文件夹已经不是本体
    （本体被挪走了）时，它是“moved”：`start` 删掉它、按原来的授权新建一个。
  - 发布到宿主机的端口：`start` 在新建容器（或启动已有的容器）之前检查每个端口，先于删掉旧容器。占着它的可以是另一个 Mindform 的容器
    （`docker ps -a --filter label=mindform.home`，停着的也算）、另一个 Mindform 的设置（它的下一个容器会要）、本机上别的程序（试着
    `bind` 一下），或者这个 Mindform 自己的另一项设置；地址 `0.0.0.0`、`::` 和任何地址都相撞。有冲突时拒绝，说出是谁占着，
    给出同一地址上一个空着的端口。`docker run` 仍然失败时删掉它留下的半成品容器。`doctor` 做同样的检查（自己正在运行的容器占着的不算）。
  - 向导给桌宠的 `publish` 默认取 `127.0.0.1` 上从 8716 起第一个空着的端口。
  - 镜像各用各的：每个本体记着自己的（见“镜像”），别处的 `build` 不改变它。
  - 宿主机上别的东西不按 Mindform 分开：仓库、`~/.config/mindform/owner.nsec`（主人的密钥，
    同一个主人共用；`--owner-key`、`$MINDFORM_OWNER_KEY` 指定别的），以及部署在外面的遥测和中继（多个 mind 共用一套）。
    没有 systemd 单元、Docker 网络或卷：本体以绑定挂载进入容器。
- 内核是常驻进程，是 Mindform 的 Patchbay 节点，监听 `patchbay.listen`。
- 每个启用的模块是内核的子进程，各自监听 `127.0.0.1:<port>`；内核连接它们。模块退出后内核重新启动它（见“模块”）。
  身体模块例外：同一时刻只运行 Mindform 所在的那一个（见“身体”）。
  启动、停止、重启模块不影响 Agent 进程。
- **本地时间是主人的**：启动器、内核把 `TZ` 设为 `owner.timezone`，内核启动的模块、Agent 和 Agent 运行的命令
  （`date`、git 的提交时间）都继承它，不管宿主机、容器（例如 Docker Desktop 的虚拟机里是 UTC）原来在哪个时区。
  所以环境事实 `now`、信号的时间、做梦的时段、心跳的安静时段、提醒的 `at`（不带时区的按主人的时区解读）、
  `kernel/slept`、`kernel/trouble`、信的编号、资源模块按天的统计、模块的 `health`、日志的时间、`mindform status`
  都是同一个时区。带偏移的时间都写成 ISO 8601（`2026-12-03T15:01:00+09:00`）。笔记本跟着主人换了时区，改
  `owner.timezone` 后 `pb reload`：内核立即换用新时区，并重启所有模块（时区在模块的指纹里）；正在运行的 Agent 进程
  到下一个 session 才换。容器建立时 `mindform start` 也给它 `TZ`，那只是起点。
- 内核退出状态 0 表示停止，75 表示请求重启，78 表示读不了 `state.json`（和它的备份），其他表示崩溃。
  78 不是代码的错，启动器不回滚：它说明原因，在 `notices/` 留一句话，每分钟再试一次，直到主人放回一份读得了的状态。
- 内核和模块反复改写的小文件（`state.json`、`letters.json`、收件箱里的信号、时间模块的 `alarms.json`、`pace.json`，
  资源、邮件、Gate 模块的状态）都经 `lib/durable.py` 完整写入并留备份；模块读到坏文件时把它放到一边（`*.broken-<时间>`）、
  读备份或从空开始，并记 ERROR 日志，不会因此起不来。资源模块的 `turns.jsonl` 跳过读不了的行（断电时写了一半的最后一行）。

## 授权

授权是容器的属性，由主人在 `mindform start` / `restart` 时给出，记在容器的标签上；它不在本体里，Mindform 不能自己授予。
不带授权参数时沿用现有容器的授权；没有容器时都不授予。

| 参数 | 授予 | 实现 |
|---|---|---|
| `--root` / `--no-root` | 容器内的 root | 环境变量 `MINDFORM_ROOT=1`；入口为运行用户写入免密码的 sudo 规则。 |
| `--host` / `--no-host` | 宿主机的 root（包含 `--root`） | `MINDFORM_HOST=1`，容器以 `--privileged --pid=host` 运行；`host COMMAND` 用 `nsenter` 进入宿主机的命名空间，以 root 执行命令。 |

授权变化时，boot 工具在 `notices/` 留一句话。

## 单例

启动器对 `.mindform/lock` 加排他的 `flock`，直到退出。加不上锁就拒绝启动，并报告 `pid` 里记录的持有者。
boot 工具在 `start` 前做同样的检查。同一时间至多一个 Agent 进程。

## Patchbay 约定

Mindform 节点的 ID 是 `mind.name`。它在每条连接上有：

| 端口 | 方向 | 类型 | 内容 |
|---|---|---|---|
| `sense` | 输入 | `*/*` | Mindform 感知到的一切。 |
| `say` | 输出 | `text/plain` | Mindform 说出的话：它用 `pb say` 说的每一句。Agent 写出的文字是它自己的思考，不发送。做梦时 `pb say` 被拒绝。 |
| `state` | 输出，`retain` | `application/json` | `{"status": "idle" \| "awake" \| "dreaming" \| "birth" \| "unwell", "since": <秒>, "heard": <内核本次运行收到的信号数>, "pending": <尚未处理完的信号数>, "trouble"?}`。`unwell`：回合接连失败、想不了事情时的空闲（见“回合”），这时带 `trouble`。 |
| `agent` | 输出 | `application/json` | Agent 底座报告的事实。每个回合结束时：`{"event": "turn", "kind", "ok", "seconds", "context_tokens", "cost_usd", "tokens": {"input", "output", "cache_read", "cache_write"}, "models"}`；底座报告订阅限额时：`{"event": "limits", "limits": <底座给出的原样>}`。`cost_usd` 是这个回合按标价折算的成本。 |
| 与对方每个输入同名 | 输出 | 与对方的输入相同 | 对方输入的镜像。Mindform 通过它向对方发信号。 |

接线规则：

- Mindform 在收到对方的 `hello` 后，为对方的每个输入加上同名、同类型的输出并重发 `hello`；
  并把 `sense` 订阅到对方的每个输出。
- 模块和控制台把自己的每个输入订阅到对方的同名输出（类型兼容时）。
- 对方的输出 `badge` 是保留的名字：它是红点，不是交给 Mindform 的信号（见“模块”的“红点”）。
- 端口可以带 `x-doc`：一行用法说明。

控制台节点的 ID 是 `console`，有输出 `text`（`text/plain`）和输入 `say`、`state`。

## 回合

Agent 是一个常驻进程，内核把消息写进它的标准输入。Agent 读到一条消息的时机：

- 空闲时：立即，开始一个回合；
- 正在执行工具时：当前这次工具调用返回之后，在同一个回合内；
- 正在生成回答时：这段回答结束之后，作为下一个回合。

内核不打断 Agent。信号的处理：

1. 收到的信号写入 `inbox/`。带 `flush` 的信号先丢弃 `inbox/` 里同一节点、同一输出的信号。
2. 内核把 `inbox/` 里尚未写出的信号立即写给 Agent，同一时刻的信号合成一条消息。
   Agent 不空闲时，带 `flush` 的信号不写出，等到 Agent 空闲。
3. Agent 读到一条消息时回显它的标记。回合成功结束后，这个回合读到的消息所含的信号从 `inbox/` 删除。
4. 回合失败（Agent 报错、进程退出，或 `agent.turn_timeout_minutes` 内没有任何输出）时，已写出而未删除的信号全部恢复为未写出，
   内核结束 Agent 进程，在 `agent.retry_seconds` 后重新启动并重写，间隔每次加倍，至多 600 秒。
   因此一个信号至少被交付一次，可能多于一次。Agent 在失败的回合里读到过的信号，重写时带 `shown`（此前读到过几次），
   模板 `again` 接在它的标题行后面，告诉 Agent 它要的事可能已经做过了。
   “没有任何输出”按单调时钟计：主机睡着的时间不算沉默（见下面的 `kernel/slept`）。
   等待重试时，有人在上次失败之后直接对 Mindform 说话（控制台的信号，或它所在的身体的 `text`、`touch`、`call`），
   内核立即再试一次（每个这样的信号一次）：网络可能已经回来了，不必让主人等满间隔。`kernel/slept` 之后失败计数从头开始。
5. 回合接连失败 3 次，Mindform 就是“想不了事情”：内核把 `state` 的空闲改为 `unwell`，带
   `"trouble": {"kind": "auth" | "limit" | "network" | "other", "since", "failures", "error"}`（`kind` 按错误文字判断：
   登录、用量上限、网络），记在 `state.json`，桌宠的面孔和 `mindform status` 显示它（`auth` 时提示 `mindform auth`）。
   此后每次重试前，内核在 `inbox/` 放一个 `kernel/trouble`（带 `flush`）：`trouble` 加上 `until`、`minutes`（想不了事情多久了）
   和 `waited`（有几个信号在等）；它和等着的信号一起写出，重试成功时 Mindform 就知道了。成功的回合结束 `trouble`。
6. 回合因为订阅的用量到了上限而失败，而且知道限额什么时候重置时，内核不按第 4 条重试，而是**歇到重置之后**：
   重置时间先看错误文字（`…|<秒>`、`resets in 2h 30m`、`resets 3pm`、`resets 3:30pm (Asia/Tokyo)`、`resets Dec 5, 3pm`；
   没写时区的按 `owner.timezone`，内核让 Agent 的本地时间就是它），再看底座最近一次报告的限额（`rate_limit_info` 里
   `status` 为 `rejected` 的那一项的 `resetsAt`，也就是资源模块记下的同一份）；要在将来、8 天以内才算数。
   这时 Mindform 第一次失败就是 `unwell`，`trouble` 的 `kind` 是 `limit`，另带 `resting_until`（重置时间加 60 秒，按
   `owner.timezone` 的 ISO 8601），桌宠的面孔、控制台和 `mindform status` 显示“歇到 HH:MM”。歇着时什么回合都不开始：
   有人说话也不提前重试（Agent 答不了，只会再失败一次），心跳和来信在 `inbox/` 里等，也不做梦。
   重置的时间按墙上时钟：主机中间睡着了，醒来时若已过了就立刻重试。内核重启后立即再试一次（这是想在重置前
   试一试的办法，比如主人换了账号），又被拒就接着歇。
   到时内核放出 `kernel/trouble`（带上 `resting_until`）和等着的信号一起重试；又因上限失败且有新的重置时间就再歇，
   不知道何时重置的上限失败（例如只有 `429`）仍按第 4 条重试。

一条消息由模板拼成：`turn`，然后每个信号一份 `signal`。

Agent 写出的文字是 Mindform 自己的思考：记进遥测和 `turns.jsonl`，不发送给谁。它要说话时运行 `pb say`，
内核把这句话从输出 `say` 发出去（控制台和当前身体订阅它）；一个回合可以说零句、一句或几句。

内核只了解 `creed/identity/`：信条文档的其他部分怎样组织、怎样找回，由 Agent 自己决定。
内核不把任何记忆内容放进提示词。

内核启动时向自己发一个信号 `kernel/boot`，带上 `notices/` 里的内容。内核自己的信号还有 `kernel/module`
（模块接连崩溃与恢复，见“模块”）、`kernel/embodied`（换了身体或位置，见“身体”）和 `kernel/reload`（boot 工具触发的重新加载，见“boot 工具”）。

主机睡着（笔记本合盖、挂起）时内核和一切一起停下。内核每 10 秒有一次脉搏（`.mindform/alive`），一次脉搏比上一次晚到
超过 2 分钟（墙上时钟或单调时钟），就是内核在这段时间里没有运行：主机睡着了，或进程被暂停。这时内核在 `inbox/` 放一个
`kernel/slept`：`{"from", "to", "minutes"}`（按 `owner.timezone`），带 `flush`：它不单独开始回合，随下一个回合交给 Mindform；
几次还没交出的睡眠合成一个（`from` 取最早的，`minutes` 相加，`times` 是次数）。正在进行的回合不因这段沉默失败，从醒来时重新计时。
内核启动时，若上一次脉搏在 2 分钟以前，`kernel/boot` 带上 `"down": {"from", "to", "minutes"}`。

## 模板与环境事实

内核对 Agent 说的每一句话都来自 `kernel/prompts/` 里的模板。模板里的 `{a.b}` 被替换为同名的环境事实；
没有这个事实时保持原样。列表以 `, ` 连接。

| 模板 | 用在 |
|---|---|
| `system` | 每个 session 的系统提示词开头，其后是身份层。它说明 Mindform 是什么、主人是谁，并写明它可以修改自己的内核、模板、模块和设置。 |
| `turn` | 写给 Agent 的每条消息的开头：环境的一行（末尾是 `{badges}`），和 `{asked}`。 |
| `signal` | 每个信号。另有 `{node}`、`{output}`、`{type}`、`{time}`、`{data}`、`{again}`。 |
| `birth` | 出生回合，接在 `turn` 之后。 |
| `dream` | 做梦回合，接在 `turn` 之后。另有 `{reason}`。 |
| `again` | 接在 `signal` 的标题行后（`{again}`），只用于 Agent 在失败的回合里读到过的信号；其余信号的 `{again}` 为空。 |
| `asked` | 填进 `turn` 的 `{asked}`，只用于含有人直接对 Mindform 说话的信号（见“回合”第 4 条）的消息，且只算话：控制台的信号、身体的 `text`；摸（`touch`）和呼唤（`call`）不用答话，不算。提醒它要回答就用 `pb say`；其余消息的 `{asked}` 为空。 |

环境事实：

| 事实 | 内容 |
|---|---|
| `mindform.toml` 的每一项 | 以 `节.键` 命名，例如 `{mind.name}`、`{owner.addresses}`。 |
| `now` | 当前时间，按 `owner.timezone`：`2026-11-24 19:00 Tue`。 |
| `session.turn` | 这是当前 session 的第几个回合。 |
| `since.turn`、`since.dream`、`since.birth` | 上个回合、上次做梦、出生在多久以前：`45s ago`、`12m ago`、`5h12m ago`、`3d4h ago`、`never`。 |
| `dreams` | 做过几场梦。 |
| `context.used`、`context.limit` | session 的上下文大小和 `dream.context_tokens`，以千 token 计：`30k`。 |
| `nodes` | 此刻连着的节点的 ID。 |
| `where` | 所在之处：`在 pet@mac`（身体@位置）、`在 pet`（身体没有报告位置），或 `不在任何身体里`。 |
| `badges` | 不为零的红点（见“模块”的“红点”），连着前面的分隔：` · 未读：zulip 8（lunch 5、plans 2），gate 1`，按节点的 ID 排；没有时为空。 |

信号的数据：JSON 按原样排版，文本按原样，其他类型存到 `workspace/received/` 并给出路径。
内核不标记信号来自谁、是否可信。

Agent 的调用：

```
claude -p --input-format stream-json --output-format stream-json --verbose
       --replay-user-messages --dangerously-skip-permissions
       --append-system-prompt-file .mindform/session/<ID>.md
       [--model M] [--effort E] [--disallowed-tools ...]
       --session-id <ID> | --resume <ID>
```

每条消息是标准输入上的一行 JSON，带一个标记；工作目录是本体。进程在第一条消息要写出时启动。环境变量：`CLAUDE_CONFIG_DIR=.mindform/claude`、
登录用的一个密钥、`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`、`MINDFORM_HOME`，`PATH` 前加 `bin/`。

登录（`kernel/agent.py` 的 `credential`）：Claude 订阅的 OAuth token（密钥 `CLAUDE_CODE_OAUTH_TOKEN`，`claude setup-token`
给出，`mindform auth` 存入），或者 Anthropic 的 API key（密钥 `ANTHROPIC_API_KEY`，`mindform auth --api-key`），按 token 计费。
`[agent] auth` 是 `"oauth"` 或 `"api_key"` 时用那一个（它的密钥没有设时回合登录失败，`doctor` 和 `start` 先指出来）；为空时
token 设了就用 token，否则用 API key。只有选中的那个进入 Agent 的环境；内核自己环境里的 `CLAUDE_CODE_OAUTH_TOKEN`、
`ANTHROPIC_API_KEY`、`ANTHROPIC_AUTH_TOKEN` 不传下去。`mindform auth` 存入一个时，另一个也设着（或 `auth` 指着另一个），
就把 `auth` 设为刚存入的这个：最后存入的就是用的。内核在每个回合的报告（输出 `agent`）里带上 `billing`
（`subscription` 或 `api`），`pb status` 里有 `auth`。API key 没有订阅的窗口：资源模块的 `limits` 为空，窗口告警不响（见
`modules/resource/README.md`）。

### Codex 底层

`[agent] substrate = "codex"` 时，Agent 是 OpenAI 的 Codex（`kernel/agent.py` 的 `Codex`），跑在 ChatGPT 订阅或 OpenAI 的
API key 上。内核用的接口和事件与 Claude Code 的相同，内核别的部分不知道底下是哪一个。

```
codex app-server -c cli_auth_credentials_store="file"|"ephemeral"
```

每个 session 一个进程，标准输入输出上是 JSON-RPC，每行一条。方法和字段取自 `codex app-server generate-json-schema`
（codex-cli 0.177.3，镜像里钉的就是这一版；换版本要对着新的 schema 和 `tests/fake_codex.py` 再核一遍）。

| 内核要的 | Codex 的 |
|---|---|
| 新 session / 续 session | `initialize`、`initialized`，然后 `thread/start` 或 `thread/resume`（`threadId`）。参数：`cwd` 是本体，`approvalPolicy: "never"`、`sandbox: "danger-full-access"`（容器就是边界，和 `--dangerously-skip-permissions` 一样），`developerInstructions` 是 session 的系统提示，`model` 取 `[agent] model`。session ID 对应哪个 thread 记在 `.mindform/codex-threads.json`。 |
| 空闲时来的消息 | `turn/start`（`input` 一段文本，`clientUserMessageId` 是消息的标记，`effort` 取 `[agent] effort`）。 |
| 做事时来的消息 | `turn/steer`（`expectedTurnId` 是进行中的 turn）：插进当前的 turn。Codex 不收时（turn 刚好结束，或是不收输入的 turn，比如 review、压缩），留到 turn 结束，作为下一个 turn 开始。 |
| `read` | 带着那个标记（`clientId`）的 `userMessage` 条目出现时：消息已经在 turn 里。 |
| `text`、`block` | `item/completed` 的 `agentMessage` 是它写的字；`commandExecution`、`fileChange`、`mcpToolCall`、`dynamicToolCall`、`webSearch` 是工具调用（开始时一个 `tool_use`，结束时一个 `tool_result`；名字是 `shell`、`apply_patch`、`mcp__服务器__工具`、工具名、`web_search`）。 |
| `context` | `thread/tokenUsage/updated` 的 `last.inputTokens`（最近一次请求的输入，含缓存的）。 |
| `rate_limit` | `account/rateLimits/updated`，和开始时问一次的 `account/rateLimits/read`（只在订阅上）。换成 Claude Code 的形状：`primary`、`secondary` 按 `windowDurationMins` 起名（300 → `five_hour`，10080 → `seven_day`，别的 `<分钟>_minutes`），`usedPercent / 100` 是 `utilization`，`resetsAt` 照旧；用满的窗口是 `rejected`，顶层的 `status`、`rateLimitType`、`resetsAt` 说的是它。资源模块、窗口告警、“歇到重置之后”都照常。 |
| `result` | `turn/completed`：`status` 是 `completed` 就是成功；失败时错误是 `turn.error` 的 `message`，后面括号里是 `codexErrorInfo` 的名字拆成的词（`usageLimitExceeded` → `usage limit exceeded`），内核照旧从词里分出登录、限额、网络。token 是这个 turn 里 thread 累计用量的增量；`total_cost_usd` 是 0。 |
| `exit` | 进程结束。握手、登录或 thread 开不了（比如要续的 thread 不在了）时，内核结束进程，把那句错误作为退出的原因。 |

环境变量：`CODEX_HOME=.mindform/codex`（Codex 的状态：thread 的记录、订阅的登录），`HOME`、`MINDFORM_HOME`、`PATH` 同上。

登录：`[agent] auth` 是 `"chatgpt"` 或 `"openai_api_key"`；为空时，本体里有订阅的登录就用订阅，否则用 key。

- ChatGPT 订阅没有长期 token。`mindform auth --chatgpt` 在镜像里运行 `codex login --device-auth`（设备码：在任何机器的浏览器里
  输入它给的码），登录留在本体的 `.mindform/codex/auth.json`，Codex 自己续期。`billing` 是 `subscription`。
- OpenAI 的 API key 是密钥 `OPENAI_API_KEY`（`mindform auth --openai-api-key`）。`codex app-server` 不从环境变量里取 key
  （实测），所以内核握手后用 `account/login/start`（`{"type": "apiKey"}`）交给它，并让它只记在内存里
  （`cli_auth_credentials_store="ephemeral"`）：key 不写进 `auth.json`，也不在 Agent 运行的命令的环境里。`billing` 是 `api`。
- 两种底层的登录变量（`LOGINS`）都不从内核的环境传下去。`mindform auth` 存入哪一种，`substrate`（和 `command`，如果没被改成别的）
  就换成那一种的：最后存入的就是用的。

手册：Codex 自己读 `AGENTS.md`，不读 `CLAUDE.md`。本体里没有 `AGENTS.md` 时，内核把 `CLAUDE.md` 的全文接在系统提示后面一起
交过去（session 开始时的内容）。没有替本体建一个指向 `CLAUDE.md` 的 `AGENTS.md`：那是内核往 Mindform 自己的、进 git 的地方
写文件；Mindform 自己建了 `AGENTS.md`，就以它为准，内核不再附 `CLAUDE.md`。

要续的 session 没有记下 thread（它是在 Claude Code 上开始的）时，在一个新 thread 里接着走：上下文是空的，身份层照旧。

和 Claude Code 不一样、第一版不做的：

- **帮手（子代理）**。Claude Code 的 Agent 工具没有对等的接法。Codex 自己起的帮手是另外的 thread，它们做了什么不进记录
  （`block` 的 `parent` 总是空的），也没有“帮手回来后 Agent 自己开始一个回合”。
- **skills**。Codex 不读 `.claude/skills/`，读它自己的（`CODEX_HOME/skills`）。本体的 skills 在 Codex 上不会自动生效。
- **Codex 自己的遥测**。只有内核记的那部分（提示、文字、工具调用和结果、回合）进遥测；`[telemetry] claude_code` 对它不起作用。
- **费用**。Codex 不报价钱：`cost_usd` 总是 0，只记 token。用 API key 时资源模块里按 `cost_usd` 设的告警不会响，要按 token 设
  （`{"id": "day", "own": "output", "hours": 24, "above": …}`）。
- **`[agent] disallowed_tools`** 是 Claude Code 的工具名，Codex 忽略它。
- **长输出**。Claude Code 把过长的工具输出存成文件，内核再读回全文；Codex 给什么就记什么。
- 没有用真的订阅或 key 跑过一个完整的回合：握手、开 thread、续 thread、`turn/start`、`turn/steer`、`userMessage` 的回显、
  API key 的登录、失败的 turn 是对着真的 `codex app-server`（没登录）核实的；`steer` 进去的话模型在哪一步读到、token 用量和
  限额通知的实际取值，只读了 schema。

## Session 与身份层

- 同一时间只有一个 session，对应一个 Agent 进程。新 session 的进程以 `--session-id` 启动；
  进程因内核重启或失败而重新启动时用 `--resume`。（Codex：`thread/start`、`thread/resume`，见“Codex 底层”。）
- 新 session 建立时，内核把模板 `system` 和 `creed/identity/*.md`（按文件名顺序）拼成快照，
  这个 session 的进程每次启动都以它追加到系统提示词。
- session 只在出生和做梦之后更换。内核重启、容器重启不更换 session。
- 一个 session 的第一个回合失败时，丢弃它的 ID，下次用新的 ID。

## 出生

本体尚未出生时，内核先运行出生回合，此时不处理任何信号：身份层只有 `seed.md`，
提示词要求 Agent 用第一人称写出自己的身份层（`core.md` 你是谁、`voice.md` 怎么说话、`appearance.md` 样子）、
把已知的事实记进语义记忆、把出生记进时间线并提交。
向导只写 `seed.md`，不替 Mindform 写身份层：身份层的每一句都由 Mindform 自己写下，主人的原话留在 `seed.md`
（和 genesis 提交）里。`seed.md` 按身份层的分法分节（你是谁、你怎么说话、你的样子、主人希望你先帮忙的事、
你和主人在哪里说话），出生时一节对应一个文件。
回合成功后内核结束 Agent 进程，提交剩余改动（`birth: <名字>`），标记已出生，更换 session。

## 做梦

内核在 Agent 空闲时检查。当前 session 至少完成过一个回合，并且满足下列之一时做梦：

- 有请求：Agent 运行了 `pb dream`，或主人运行了 `mindform dream`；
- session 的上下文达到 `dream.context_tokens`；
- 醒着的时间已达到 `dream.max_awake_hours`；
- 醒着的时间已达到 `dream.min_awake_hours`，当前时间在 `dream.window` 内（按 `owner.timezone`），
  并且没有人在：控制台没有连着，15 分钟内没有人直接对 Mindform 说话（见“回合”第 4 条），主机醒来已超过 20 分钟
  （刚打开盖子的笔记本前多半有人）；
- 主机睡着或内核停下的时间盖住了 `dream.window` 的一部分（`kernel/slept`，或启动时的 `down`；记在 `state.json` 的
  `night_missed`），醒着的时间已达到 `dream.min_awake_hours`，并且没有人在、20 分钟没有回合、20 分钟没有人说话：
  这是白天里第一段长长的安静，梦在这时做（缘由 `the night passed while the host slept`），而不是等到 `max_awake_hours`。

醒着的时间是当前 session 里内核运行的时间（session 的 `awake_seconds`，内核每分钟记一次）：主机睡着、内核停下的时间不算。

有人直接对 Mindform 说话的信号（见“回合”第 4 条）还在等待时，除了请求的梦，不做梦：先回答，下次空闲再做梦。

做梦是当前 session 的最后一个回合。提示词要求 Agent：写时间线的一页（记录加一段散文式的梦）、
归纳语义记忆、整理程序记忆和 skills、修订身份层、提交。期间到来的信号留在 `inbox/`，不写给 Agent；`pb say` 被拒绝。
回合成功后内核结束 Agent 进程，提交剩余改动（`dream: <日期 时间>`），记录做梦时间，更换 session。
回合失败时 session 保留，600 秒后才再次因非请求的条件做梦。

## 改变自己与回滚

- `modules/` 和 `[modules.*]`、`[dream]`、`[owner]`、`[embodiment]` 的改动由 `pb reload` 在内核运行时生效，回合中也可以：
  内核先运行与启动器相同的检查（`main.py --check`，作用于磁盘上的代码和设置），不通过则什么都不改，回复错误。
  通过则重新读取 `mindform.toml` 和 `secrets.env`，按模块的指纹（它的设置表、它列出的密钥的值、它的脚本所在文件夹里
  `*.py` 的哈希）启动新启用的、停止删除或停用的、重启指纹变了的模块（身体只算所在的那一个，见“身体”），并换上新的 `[dream]`、`[owner]` 和 `[embodiment]`
  （`[owner]` 在下一个 session 的系统提示里生效）。回复 `{"started", "stopped", "restarted", "unchanged", "applied",
  "needs_restart"}`；`needs_restart` 列出内核启动以来变了、只有重启才加载的：`kernel/`、`lib/`、`[agent]`、`[patchbay]`、
  `[mind]`，以及没有模块列出的密钥（`secret NAME`，可能是 Agent 的）。`bin/` 每次调用时读取，不需要重启。
- 其余改动运行 `pb restart`；内核在 Agent 空闲后以状态 75 退出，启动器重新启动它。Agent 进程随之结束，它在后台留下的任务也结束。
- 启动器每次启动内核前运行 `kernel/main.py --check`：读取设置，导入内核，编译启用的模块的脚本；
  启用的模块端口不能重复，也不能等于 `patchbay.listen` 的端口。
- 启动内核时，启动器把上述五项复制为候选版本；内核完成一个回合后，候选版本成为 `good/`。
- 检查不通过，或内核连续两次在完成任何回合前崩溃时，启动器回滚：先试 `good/`，再试出厂副本（不含 `mindform.toml`；
  本体装着的身体的模块从镜像的 `/opt/mindform/mindkit/<名字>/module` 放回，没装的不带进来）。`look/` 不是代码，回滚不碰。
  被替换的版本存入 `broken/<时间>/`，并在 `notices/` 留下说明。都不能通过检查时启动器以状态 1 退出。
- `mindform repair` 把仓库里的 `body/` 代码（和本体装着的身体的模块，来自 `mindkit/`）放回本体，原有的存入 `broken/`；
  `look/` 不动。MindKit 之前的本体，`repair` 和 `upgrade` 一样先把它带进 MindKit 的布局（见“升级”）。

## 升级

`mindform upgrade` 把仓库里新的 `body/` 代码合并进本体，保留本体自己的改动。它只动 `kernel/`、`lib/`、`modules/`、`bin/`；
`creed/`、`workspace/`、`CLAUDE.md`、`mindform.toml` 和 `.mindform/` 的运行时状态不动。
属于 Mindform 自己的文件夹（`mindform` 的 `OWN`，现在只有形象 `look/`）也不动：它们像身份层一样是它自己的，
不合并、不报告，基准里有什么都一样；所以出厂的形象换了（比如默认成了史莱姆），已有的本体照旧是原来的样子。
本体装着的身体（有 `modules/<名字>/`、MindKit 里有 `<名字>` 的）的代码来自 `mindkit/<名字>/module/`：仓库的一方和
基准都是 `body/` 加上这些模块拼成的，本体没装的身体不带进来。

- 基准：本体记着它的代码来自仓库的哪个版本（`.mindform/base/` 和 `base.json`）。没有记录的本体（早于这个命令）要用
  `--base 提交` 指明；不指明时拒绝，并给出代码最接近的提交。
- 逐个文件三方合并（基准、本体、仓库）：只有仓库改了的，取仓库的（包括新增和删除）；只有本体改了的，留本体的；
  都改了的文本文件用 `git merge-file` 合并。仓库删掉、但设置启用着的模块，留着。
- 冲突：本体的文件不动，不往正在运行的代码里写冲突标记。带标记的合并结果（`--diff3`：本体、基准、仓库），
  或二进制文件、一方删除时仓库的版本，放在 `.mindform/upgrade/<时间>/<路径>`，由 Mindform 自己取舍。
  升级后基准就是仓库的新版本：Mindform 不处理的冲突，本体的版本成立，以后的升级不再问。
- 模板：`CLAUDE.template.md` 和 `body/` 里代码之外的文件（`creed/` 的骨架等）不合并，只把改动写进
  `upgrade/<时间>/template.diff`、新版本放在 `template/`，告诉 Mindform。`mindform.toml` 不改，
  只报告 `init` 现在会写、而它没有的节和键：内核对缺的键用默认值，新模块在它的节出现之前不启用。
- 安全：合并结果先在 `upgrade/<时间>/stage/` 里拼成完整的代码，带上本体的 `mindform.toml` 做启动器的检查
  （`kernel/main.py --check`；容器在运行时在容器里，否则在本体的镜像的新容器里，没有 Docker 时在本机）。不通过则什么都不改。
- 镜像：本体记着的镜像和这份代码的不是同一个（ID 不同）时，`upgrade` 也把本体换过去。这份代码的镜像还没有时先取得它
  （和 `build` 一样），启动器的检查在新镜像的新容器里做（代码没变时检查本体现在的代码）；通过了，代码换上之后才记下新镜像，
  不通过则代码和镜像都不换。`--dry-run` 报告镜像会怎样换。`--restart` 且容器在运行时，用新镜像新建容器（授权照旧）；
  否则容器继续用旧镜像，直到 `restart --recreate`。报告和告诉 Mindform 的话里都写着镜像的变化。没有 Docker 时镜像不动，报告里说明。
  通过后再确认本体的代码在合并期间没有变，然后把变了的目录整个换上，原来的移到 `upgrade/<时间>/before/`。
  `good/` 不动，启动器的回滚照旧。
- 生效：内核在运行时，boot 工具让它 `pb reload`（代码变了的模块重启），并随 `kernel/reload` 告诉 Mindform 改了什么；
  没有内核在运行时留在 `notices/`。`kernel/`、`lib/` 变了时只告诉 Mindform 需要 `pb restart`；`--restart` 时由 boot 工具
  请内核在当前回合结束后重启。改动留在工作区，由下一场梦提交。
- MindKit 之前建立的本体：本体装着的身体的设置里没有 `embodiment` 时加上 `embodiment = true`；有 `modules/pet/skin/`
  而没有 `look/` 时把它原样挪到 `look/`；`[modules.pet] skin` 是原来的默认值 `modules/pet/skin` 时改成 `look`。
  这几步在合并结果通过检查之后、换上代码之前做（拼合并结果时不带 `modules/pet/skin/`），写进报告，并告诉 Mindform；
  做过就不再做。`modules/pet/skin/` 在迁移之前也不算代码：不合并、不报告，`repair` 放回原处。没有基准的旧本体，
  `--base` 指的提交可以早于 MindKit：那时的 `body/modules/pet/` 就是 pet 的代码。
- `--dry-run` 只列出每个文件会怎样，不写任何东西。
- 以 root 运行而本体不属于 root 时拒绝：换上的文件要属于 Mindform 运行的用户。

## 模块

每个模块是一个独立进程和独立的 Patchbay 节点，以 `--port`、`--data`、`--config`（`[modules.<名字>]` 的 JSON）启动。
`secrets` 里列出的密钥以环境变量传入。端口和数据格式见各模块的 README。
`command` 缺省时运行 `modules/<名字>/node.py`；给出时，它命名的第一个 `.py` 文件是模块的脚本（几个模块可以共用一份代码）。

- 模块退出后，内核 1 秒后重新启动它；启动后 60 秒内就退出的，间隔从 2 秒起每次加倍，至多 60 秒。接连三次 60 秒内退出时，
  内核在 `inbox/` 放一个信号 `kernel/module`：`{"module", "event": "failing", "status": 退出状态, "log": ".mindform/logs/<名字>.log"}`；
  此后它连续运行 60 秒时再放一个 `{"module", "event": "recovered", "log"}`。只告诉 Mindform，不回滚模块。
- 停止一个模块：先拒绝发给它的信号（`pb emit` 立即报错），等已排队发给它的信号发完（至多 2 秒），断开连接，
  SIGTERM，5 秒后 SIGKILL，等它退出后才返回，新进程因此能用同一个端口。
- `pb restart <模块>` 立即重启一个模块，用磁盘上的代码和正在生效的设置、密钥；不做检查。
- `pb reload` 和 `pb restart <模块>` 等新启动的模块连上（至多 10 秒）后才回复。重启的 `pet` 会重新发 `places`，可能多一个回合。

### 红点

一个节点有 Mindform 还没看的东西（没送来的消息、信）时，可以在输出 `badge` 上报告有多少，像手机上的红点：
`{"count": 非负整数, "text"?: 一句话}`，`text` 说多在哪里（例如 Zulip 模块的 `lunch 5、plans 2`）。

- 它不是信号：内核只留每个节点最新的一个，不放进 `inbox/`，不开始回合，不交给 Mindform，不算 `pending`，不算 `heard`。
  `count` 为 0 时去掉那个节点的红点；格式不对的丢掉，记一条警告。
- 内核把不为零的红点写进每条消息的环境行（环境事实 `badges`）：` · 未读：zulip 8（lunch 5、plans 2）`，
  几个节点以“，”隔开；`text` 超过 40 个字时截成 39 个字加“…”。Mindform 想看时自己去取（Zulip 的 `unread`、`read`）。
- 节点断开（模块停了、重启了）时它的红点随之去掉。模块应当把 `badge` 设为保留的输出（`retain`），重新连上时内核立刻又有它。
- 遥测照样记下（`mindform.signal`，`signal.output` 为 `badge`）。

现在 Zulip 模块有它；邮件、Gate 也可以用。

### 身体

`[modules.<名字>]` 里 `embodiment = true` 的模块是**身体**：Mindform 被看见、被触碰、在某处行动的地方（设计见 `Embodiment.md`）。
Mindform 同一时刻只在一个身体里：启用的身体模块中，内核只运行它所在的那一个，其余的启用着但不启动，`pb modules` 显示 `dormant`。
例外是**留守的身体**（`standby = true`，桌宠默认如此）：Mindform 在别的身体里时它照常运行（`pb modules` 显示 `standby`），只为告诉
看着它的人 Mindform 在哪里，并把呼唤递过来。Mindform 不在它那里：`body` 不指它，按名字发给它也拒绝，它报告的 `places` 不叫醒 Mindform。
它从内核的输出 `embodied`（保留，带 `flush`）知道 Mindform 在哪里：`{"body", "place", "name"?}`，`name` 是那个身体给这一处起的名字
（`places` 里那一项的 `name`）；启动时环境变量 `MINDFORM_BODY`（所在的身体）和 `MINDFORM_MODULE`（自己的名字）已经说明了它在不在这里。
邮件、Zulip、Gate 这样的通路不是身体，不受这条约束。

- **所在之处**是身体加位置，写作 `pet@mac`，记在 `state.json` 的 `where`（`{"body", "place"}`），重启后仍在。
  启动时：记录的身体仍是启用的身体，就是它；否则 `[embodiment] start`；它也不是启用的身体时，按名字的第一个身体；
  没有身体时不在任何身体里。Mindform 照样醒着、收信。
- **位置**来自身体：身体在输出 `places`（保留，内核转给 Mindform 时加 `flush`）上报告
  `{"here": 位置 | null, "places": [{"place", "since", "last_contact"?}]}`。内核记着当前身体最近的一份，用来回答 `pb go` 和填环境事实 `where`；
  报告的 `here` 不为空时，记为所在的位置。身体启动后一分钟内，内核把它带到记着的位置：身体报告这个位置可去、而此刻不在那里时，
  在身体的输入 `go` 上发一次 `{"place"}`。这一分钟里身体报告的别的位置不记下。
- **`pb go 身体[@位置]`**（控制请求 `{"cmd": "go", "to", "by"}`）：
  - 换身体是热插拔：停下旧的身体模块（按“停止一个模块”），启动新的，等它连上。留守的身体离开时不停、回来时不重启，回来时补上信件。新的 60 秒内没有连上，或接连三次早早退出，
    就停下它、重新启动旧的，回复错误。给了位置时，新身体报告这个位置可去后内核在 `go` 上发它，至多等 10 秒它报告到了。
  - 同一个身体里换位置（`@位置` 或 `身体@位置`）只在 `go` 上发 `{"place"}`，不重启；身体没有输入 `go` 时拒绝。
    还没出现在 `places` 里的位置也发：身体的 `places` 要等位置稳定才报告，刚连上（比如刚改了名字、叫过 Mindform）的那处
    身体已经有了。身体在 `error` 上回答它没有这一处（`{"error", "request": {"place"}, "places"?}`）时，内核以
    “没有这一处”拒绝（列出身体回答里的 `places`，没有时是报告过的），这个 `error` 不再交给 Mindform。
    10 秒内它报告到了才算换了，否则回复错误（它之后到了，`places` 会告诉 Mindform）。
  - 换完，内核在 `inbox/` 放一个信号 `kernel/embodied`：`{"from": "pet@mac", "to": "pet@phone", "by": "mind" | "owner" | "fallback"}`。
    `by` 是请求里说的：`pb go` 说 `mind`，`mindform go` 说 `owner`。回到旧身体时是 `fallback`，`from` 是没能去成的身体，
    另带 `error` 和 `log`（新身体的日志）。
  - **送走**：当前身体在输出 `sent_off` 上报告主人把 Mindform 从所在的那一处送走了（`{"place", "by": "owner"}`）时，内核把记着的
    位置清空（`where` 的 `place` 为 `null`：重启后不带回去），并放一个 `kernel/embodied`：
    `{"from": "pet@mac", "to": "pet", "by": "owner", "sent_off": true}`；`sent_off` 本身不再交给 Mindform。
  - 不带参数：现在在哪，每个身体的状态，当前身体报告的位置。
- **`body`** 是当前身体的别名：`pb emit body <端口>` 发给当前身体的节点。不在任何身体里，或当前身体还没连上时拒绝并说明。
  按名字发给一个不在的身体（`dormant`、`standby` 的）时拒绝，并提示 `pb go`。
- **说出的话**和 `state` 是 Mindform 节点的输出，连着的节点照常订阅；别的身体不在运行，留守的不把它们给人看，所以只有当前身体和控制台听得见（桌宠的客人除外）。
  换了身体，新的身体连上时订阅 `say`、`state`，并收到保留的 `state`。
- **信**归内核：`pb emit body letter '{"id"?, "title", "body"}'`（发给身体的名字也一样）由内核收下，不管在不在身体里。
  信的规则和上限沿用 `pet` 原来的：标题至多 200 字、正文至多 100000 字，`id` 缺省时内核给一个（`时间-4位十六进制`），
  与留着的信相同时替换它、重新算未读；留最新的 100 封、整体不超过 4 MiB。格式不对时 `pb emit` 直接报错。
  信存在 `.mindform/letters.json`（`[{"id", "title", "body", "time", "read"}]`，最早的在前），是唯一的记录。
  内核把全部的信作为保留信号（带 `flush`）发到当前身体的输入 `letters`：`{"letters": [...]}`，来信或已读时重发；
  换了身体，新的身体订阅 `letters` 时就收到全部。身体在 `read` 上报告主人第一次打开一封信（`{"id", "time"?}`）时，内核记下时间，
  再作为 `<身体>/read` 的信号 `{"id", "title", "time"}` 交给 Mindform；同一封信只交一次。内核不认识的 `id` 原样转给 Mindform。
- 兼容：没有输入 `letters`、但有旧的输入 `letter` 的身体（`pet` 在它不再自己存信之前），内核把新收下的一封信连同 `id` 发到 `letter`；
  换到这样的身体时不补发。没有 `.mindform/letters.json` 时，内核启动时把 `.mindform/modules/*/letters.json`（`pet` 自己存的信）
  接过来一次；其中打开过而 Mindform 还没听说的，作为 `<模块>/read` 交给它。
- `pb reload` 按同样的规则重新选身体：所在的身体停用了或不再是身体时，换到 `start` 或第一个身体（回复里多一项
  `embodied: {"from", "to"}`，不另发 `kernel/embodied`）；新增的身体是 `dormant`；不在任何身体里而有了身体时，进入它。
  `[embodiment]` 的改动只在没有记录时起作用。

| 模块 | 输出 | 输入 |
|---|---|---|
| `time` | `tick`（心跳）、`alarm`（到点的闹钟） | `set`（设置或取消闹钟） |
| `resource` | `usage`（限额与自身消耗）、`alert`（告警） | `agent`（Mindform 节点的同名输出）、`ask`（查询）、`set`（设置或取消告警） |
| `mail` | `mail`（来信）、`error`（没发出的信） | `send`（发信） |
| `zulip` | `message`（叫醒 Mindform 的消息）、`badge`（红点：未读的频道消息）、`unread`、`read`（两个请求的回答）、`error` | `send`、`follow`（关注一个话题）、`unread`（哪些话题有未读）、`read`（读一个话题，读过的标成已读） |
| `pet` | `text`（主人对桌宠打的字）、`touch`（抚摸）、`places`（有哪几处、在哪一处）、`call`（别处有人呼唤）、`sent_off`（在的那处被送走，内核变成 `kernel/embodied`）、`read`（主人打开了一封信）、`where`（在屏幕上的哪里）、`sight`（看到的图，文件路径）、`error` | `state`、`say`（Mindform 节点的同名输出）、`express`（表情）、`letters`（内核的信）、`go`（换一处）、`move`（走过去）、`look`、`see`（看一眼屏幕、摄像头） |
| `gate` | `message`、`digest`、`strangers`、`ack`、`invite`、`contacts`、`error`（见“身份与 Gate”） | `send`、`contact`、`invite`、`look`、`state`（Mindform 节点的同名输出） |

`resource` 只知道 Mindform 节点在 `agent` 上报告的内容：订阅限额以最近一次报告它的回合为准。`init` 设两个初始告警：
`five_hour` 和 `seven_day` 窗口的占用达到 0.8。

`mail` 的 `accept_from` 决定谁的来信会被交给 Mindform，`allow_to` 决定它能发给谁；`init` 把两者都设为 `["*"]`。
来信的信号带着 `headers`：收信服务器的验证结果（`Authentication-Results`）和表明自动邮件的头，原样给出。

`pet` 是桌宠，第一个身体。它在一个进程里有两个节点，ID 都是 `pet`，各自只有自己一面的端口。面向 Mindform 的一面与其他模块相同。
面向 face 的一面监听 `face_listen`，只在有密钥 `PET_KEY` 时监听。face 是在桌面上画出桌宠的程序，也是 Patchbay 节点，
以 `ws://<地址>/?key=<PET_KEY>` 连接：握手时 key 不对，以 HTTP 401 拒绝；key 对，接受任何 `Origin`。可以有多个 face。

- **位置**：face 在 `hello` 里用 `"x-place"` 说自己在哪一处（位置名的规则同内核：1 到 64 个 `A-Z a-z 0-9 . _ : -`；
  App 默认取设备名，浏览器里是 `browser`），没说或不合规则时以它的节点 ID 为位置。一处有 face 连着就在，最后一个 face
  断开后再留 `settle_seconds` 秒（默认 2）：立刻重连的 face 不算离开。几个 face 可以在同一处。
- **在**：同一时刻只有一处是 Mindform 所在（`here`）。没有一处是“在”的时候（刚启动、所在的那处走了），最先连上的 face
  所在的那处成为“在”；此后模块不自己换。所在的那处走了，`here` 为空，已经连着的别处不会被选中，由 Mindform 决定。
  被送走的那一处例外：在那里连上的 face 不把 Mindform 带过去（见下面的“送走”）。
  `go`（`{"place"}`）换到一处现有的位置（有 face 连着的，或最后一个 face 离开还不到 `settle_seconds` 的，不论 `places`
  报告过没有），不存在的位置以 `error` 回报（`{"error", "request", "places"}`，`places` 是模块此刻有的位置）；换的时候，最后说的那句话（还在气泡里时：按长短 3.5 到 40 秒）
  和还在脸上的表情跟过去。
- 模块对每个 face 按连接描述自己的输出：所在那处的 face 有 `state`、`say`、`express`、`letters`、`skin` 和 `presence`，
  别处的只有 `skin` 和 `presence`（形象里有它不在时的样子 `away`，和来去的 `arrive`、`leave`）。“在”换了，模块对 face 重新
  `hello`：新得到这些输出的 face 重新订阅，收到保留的那几个；失去它们的，订阅被结束。`presence`（保留）发给所有 face：
  `{"here", "name"}`，位置是 `here` 的 face 画出 Mindform，其余的画 `away`（形象没有时什么都不画）。
- **送走**：所在那处的 face 发来 `send_off`（别处来的丢弃），模块让 Mindform 离开这一处：`here` 为空（face 演 `leave`），
  立即发出 `places`，再在 `sent_off` 上告诉 Mindform `{"place", "by": "owner"}`。被送走的那一处记在模块的数据目录
  （`sent-off.json`，重启后仍在），在那里连上的 face 不把 Mindform 带过去；别处最先连上的照旧带过去。Mindform 到了任何一处
  （自己 `go`，或被别处带过去），这个记录就清掉。
- 给 face：`state`（保留）是 Mindform 的状态加上 `name`（Mindform 的节点 ID），Mindform 的节点没有连着模块时是
  `{"status": "offline", "name"}`；`say` 原样转发；`express` 只转发皮肤里有的表情名和 `none`，其余的以 `error` 回报 Mindform。
- 给 Mindform：所在那处的 face 发来的 `text`（非空文本，超过 4000 字截断）和 `touch`（`{"kind", "seconds"}`，多余的键丢弃）转发，
  格式不对的、别处来的丢弃。转发不限频率。别处的 face 发来 `call`，模块以 `call` `{"place"}` 转给 Mindform，同一处 10 秒内至多一次；
  模块不因它换位置。叫的那处还没报告过时，模块先当即发出 `places`（不等 `settle_seconds`），Mindform 和 `call` 一起知道它。
- `places`（保留，带 `flush`）：`{"here", "places": [{"place", "since", "last_contact"?}]}`，`last_contact` 是那处最近一次
  有人摸、打字或叫的时间。位置或 `here` 变了、并保持 `settle_seconds` 不变后发出；`go` 之后立即发（换到所在之处也发，内核在等）；
  模块启动后的第一份至多等 2 秒（内核要在一分钟内把 Mindform 带回记着的位置）；位置走了、`here` 为空时当即发出（已经等过了）。
  只有 `last_contact` 变了不发。第一个 face 连上之前不发。
- 信：信归内核（见“身体”）。模块从输入 `letters` 收下内核的全部信，只把格式正确的、原样作为保留信号 `letters` 转给所在那处的 face；
  内核交来之前不发（face 留着它原有的）。模块不存信。face 在主人打开一封信时发 `read`（`{"id"}`，哪一处来的都算）；
  每封信（同一个 `id` 被替换算另一封）模块在 `read` 上报给内核一次 `{"id", "title", "time"}`，直到内核的 `letters` 说它已读；
  内核没连着时等它连上，内核还没交来信时等信来了再对。旧的 pet 自己存的 `letters.json` 留在原处，由内核接管。
- 模块被停下（换了身体、重启）时，先告诉所有 face Mindform 不在任何一处，face 演 `leave`（或淡出），而不是显示离线。
- **客人**：`PET_KEY` 是主人的钥匙，拿着它的就是主人。一只大家都来看的桌宠（一个团队的）需要知道是谁在说话，也不能把
  主人的钥匙发给每个人。所以 Mindform 有客人：它自己邀请的人，每人一把自己的钥匙。邀请谁、给哪一级由 Mindform 决定，
  和它给谁写信一样，不经过主人；主人只需要给它一个别人到得了的地址（`public_url`）。
  - 邀请由 Gate 签发，pet 自己不发（见“身份与 Gate”的“名片与邀请”）：链接是 `<public_url>/join#<令牌>`。令牌在 `#` 后面，
    浏览器不把这一段发给任何服务器，所以不进代理的日志。pet 的输入 `invite` 只回答一个 `error`，说去哪里发。
    没有启用 Gate 的 Mindform 发不了网页邀请。
  - 兑换：页面 `/join`（`web/join.html`）读出令牌，`POST /join` `{"token"}` 问这张邀请是什么（Mindform 的名字、级别、`via`；形象用令牌当钥匙取
    `GET /skin`；名片取 `card.json`），让人填一个名字，`POST /join` `{"token", "name"}` 兑换。模块用 Mindform 的**公钥**验证令牌的签名
    （`npub` 设置，或 `mindform.toml` 的 `[mind] npub`），在共用的登记里查它没收回、没过期、没用完，并在登记的锁下记一次使用（`where: web`）；
    然后生成一把钥匙（256 位随机数），只把它的 SHA-256 存进 `guests.json`（`{name: {"hash", "tier", "created", "by", "via"?, "place"}}`），
    钥匙本身只在这一次回答里给出；页面存进浏览器，打开桌宠的页面。Mindform 收到 `joined` `{"who", "tier", "invite", "place", "via"?}`。
    名字 1 到 32 个字，不能是 `owner`、Mindform 自己的名字或已有客人的名字（不分大小写；重名是 409，不耗次数）。
    登记里级别是 `master` 的邀请（主人签的）页面不兑换，当作不认识的令牌。
  - 客人的 face 用客人的钥匙连接，和别的 face 一样；它的位置由模块定，不由它自报：`guest:<名字>`（名字不合位置名规则时是
    `guest:<哈希的前几位>`），一个客人的所有 face 在同一处。
  - **客人不受“只在一处”的限制。** 主人的桌面是一张桌子，桌宠站在上面或者不在；客人的页面是看桌宠的一扇窗，让桌宠为了去看
    一个人而离开其他人没有意义。所以客人的 face 不论 Mindform 在哪里都被提供 `state`、`say`、`express`，客人的 `text`、`touch`
    从客人自己的那一处转给 Mindform，带 `place`、`who`、`tier`（客人的 `text` 是 `application/json` 的 `{"text", …}`，主人的仍是
    `text/plain`：没有 `who` 的就是主人的钥匙发来的）。Mindform 说的话（`say`）在它所在的那一处和所有连着的客人那里都听得到：
    它是一只桌宠，说话是出声的；只对一个人说用 `tell` `{"to": "owner" | 名字, "text"}`。
  - `here` 仍然只有一处，说的是它**对主人**画在哪里、在哪里走动和看。客人的那一处在 face 连着时列在 `places` 里（带 `who`、`tier`），
    所以 `places` 也说出谁在；客人的 face 不把 Mindform 带过去（只有客人连着时 `here` 是空的，客人照样看得见它），客人的位置不算随身的。
    Mindform 可以 `go` 过去：那位客人的 face 这时还被提供 `said`、`move`、`look`、`see`，它可以在那块屏幕上走、看那里的桌面和摄像头，
    和在主人那里一样受那个 face 自己的开关管。`call` 从客人那里来时带 `who`、`tier`。
  - 只有主人能做的：送走（客人的 face 发来的 `send_off` 丢弃，所以 `sent_off` 和 `kernel/embodied` 的 `by: owner` 对持有主人钥匙的
    face 才成立）、读信（客人的 face 不被提供 `letters`，它的 `read` 丢弃）、给它看照片（`show`）、`locate`、`tap`，以及 HTTP 上除了
    `GET /skin` 以外的一切（`/glance`、`/act` 对客人的钥匙回答 403）。
  - 级别只有相识和朋友，模块原样带在每个信号上，不区别对待：朋友能要求什么、相识不能，由 Mindform 判断。主人不是 Mindform 能给的级别。
    管理：输入 `guests` `{"list": true}`、`{"tier", "name"}`、`{"revoke": 名字}`；收回后那把钥匙立刻不能用，拿着它的 face 被断开（关闭码 4001）。
    一个客人的 `text`、`touch`、`call` 每分钟至多转 30 个，多的丢弃。
  - 取舍：pet 不拿 Mindform 的私钥。它连着公网，是本体里最容易被攻破的进程；内核只把 `secrets` 里列出的密钥给模块，pet 的只有
    `PET_KEY`。所以邀请只能由 Gate 签，pet 只验签、查登记、记使用。两个模块不经 Patchbay 互相问（星形，都只连内核；兑换时再绕
    Mindform 的节点一圈，就要在回合之外替它转信号），而是读同一个文件：它们在同一个本体里。
- **错的钥匙**：带着钥匙的请求（握手、`/glance`、`/skin`、`/act`、`POST /join`）钥匙不对时，按来源地址记数（IPv4 按地址，IPv6 按 /64）。
  到 `fail_limit`（默认 5）次起这个地址要等：1 秒，每多一次加倍，至多 `fail_seconds`（默认 300）；等的时候它带钥匙的请求一律 429
  （带 `Retry-After`），对的钥匙也一样：地址后面是谁无从知道，猜对了就放行等于没有限制。不是 Mindform 的密钥签的、登记里没有的令牌算错的钥匙；没带钥匙、
  带的是收回了的客人钥匙（模块记着最近 1000 个的哈希）、是我们签的但已作废的邀请，都不算：它们不是猜。最后一次错的一小时后忘掉。
  同一个地址后面的人一起等（一个办公室；没写进 `trusted_proxies` 的反向代理后面的所有人），所以等得不长；这是可以被人用来
  挡住同一地址后面的人的，换来的是猜钥匙被拖慢。
- **反向代理**：模块只在来源是 `trusted_proxies`（地址或网段，默认空）里的代理时才信 `X-Forwarded-For`，取其中从右往左第一个
  不在这个列表里的地址：代理自己追加的是真的，客户端先写进去的不是。模块在容器里，宿主机上的代理经 Docker 过来，它看到的代理地址
  是容器网络的网关（常是 `172.17.0.1`），不是 `127.0.0.1`。公网发布的做法（`publish` 只在回环或私有地址、nginx 终止 TLS、
  日志不记查询串）在 `mindkit/pet/module/README.md` 的 “Behind a reverse proxy”。
- **屏幕与眼睛**：所在那处的 face 还被提供 `move`、`look`、`see`，能做到的 face（Mac App）订阅它们，做不到的（手机的页面）不订阅。
  Mindform 的 `move`（`{"x", "y"}`、`{"dx", "dy"}` 或 `{"to": "left" | "right" | "center" | "bottom"}`，格式不对的以 `error` 回报）
  转给所在那处订阅了的 face；没有这样的 face（或不在任何一处）时以 `error` 回报。face 走过去，到了报告 `where`。
  所在那处的 face 发来的 `where`（`{"x", "y", "w", "h", "screen"?, "screens"?, "by"?}`，点，从主屏左上角算起）加上 `place`，
  作为保留信号（带 `flush`）转给 Mindform：和上一份（不算 `by`）一样的不转，至多每 `where_seconds`（默认 300）秒一份（Mindform 自己 `move` 走到的立刻转），
  等着的最新一份到时发出。别处来的、格式不对的丢弃。
  `look`、`see`：模块给一个 `id`，在同名输出上问所在那处订阅了的 face，至多同时等四张；face 在 `sight` 上回答
  `{"id", "kind", "jpeg", "w", "h"}` 或 `{"id", "kind", "error"}`，第一份算数。图（以 JPEG 开头、至多 12 MiB）存进模块数据目录的
  `sight/<kind>-<时间>.jpg`，只留最新的 `sight_keep`（默认 20）张，路径在 `sight` 上告诉 Mindform；`error` 原样回报；
  `sight_wait_seconds`（默认 90）秒没有回答也以 `error` 回报。开关（允许看桌面、允许看摄像头）在 face 上，由主人开关，默认都关。
- face 的页面是模块的一部分（`web/`，Mac App 的窗口显示的也是它）。`face_listen` 上不是 WebSocket 握手的请求，模块以
  `web/` 里的文件回答（`/` 是 `index.html`；只有文件夹里、页面会有的类型、不隐藏的文件，其余 404；带 CSP），不要密钥；
  页面以 `?key=…&place=…` 打开、没有给地址时，连回它来的地方。手机的浏览器因此也是一处位置。
- 皮肤是 Mindform 的形象，本体里的一个文件夹（`skin`，默认 `look/`）：`skin.json` 和它列出的 PNG。模块读取并检查它
  （格式、`idle` 状态、每个文件在文件夹内、是 PNG、尺寸与帧数相符、整体不超过 8 MiB；可选的 `touch`、`bubble`、`note`
  是数），整份作为保留信号 `skin` 发给每个 face，
  带内容的 `hash`。模块每 `poll_seconds` 秒查看文件夹；文件变了并稳定一个间隔后重新读取，内容变了就重发，
  并更新 `express` 的 `x-doc`：它列出皮肤里的表情，Mindform 在 `pb ports` 里看到。
  检查不通过时 face 保留原有的皮肤，Mindform 收到 `error`；同一个错误只报一次。

## 身份与 Gate

格式见 `MindformSpec.md` 的“身份”。密码学（secp256k1、BIP-340、NIP-19、NIP-01、NIP-44 v2、NIP-59）在 `lib/nostr.py`，
只用标准库，对照 BIP-340 和 NIP-44 的官方测试向量。

- **密钥**。Mindform 的私钥是密钥 `MINDFORM_NSEC`（nsec），公钥写在 `[mind] npub`；主人的公钥在 `[owner] npub`。
  主人的私钥只在宿主机上：`--owner-key FILE`、`$MINDFORM_OWNER_KEY` 或 `~/.config/mindform/owner.nsec`（0600），
  不进本体，Mindform 读不到，所以它不能给自己签证书。
- **身份事件**在 `.mindform/identity/`：`delegation.json`（当前的证书）、`succession.json`（换钥后旧密钥签的指向）、
  `publish/*.json`（证书、吊销、换钥，gate 连上每个中继时发布，文件变了也发布）。它们都是签了名的 Nostr 事件，
  任何 Nostr 工具都能验证、发布。
- **boot 工具**：

  | 命令 | 作用 |
  |---|---|
  | `mindform identity init [--import-owner]` | 为 Mindform 生成密钥；主人没有密钥时生成一把（或从终端、标准输入读入 nsec）；写 `[mind] npub`、`[owner] npub`，没有 `[modules.gate]` 时加上（停用）；签一张证书。 |
  | `mindform identity show` | 两个公钥、证书是否有效（范围、期限）、吊销和换钥。不显示私钥。 |
  | `mindform identity delegate [--scopes a,b] [--days N]` | 主人重新签一张证书（默认 `chat`、365 天）。 |
  | `mindform identity revoke [NPUB] [--reason R]` | 主人吊销一个密钥（默认 Mindform 当前的）。 |
  | `mindform identity rotate` | 新密钥；旧密钥签一个指向新密钥的 `succession`；主人为新密钥签证书（沿用原来的范围），并吊销旧密钥（`rotated`）。旧私钥移到 `MINDFORM_NSEC_PREVIOUS`，gate 仍读寄给它的信。 |

  `init` 和 `rotate` 之后，boot 工具让运行中的内核重新加载（gate 因密钥变了而重启）并告诉 Mindform；
  `[mind] npub` 在内核重启后的下一个 session 进入提示词。`delegate`、`revoke` 只改身份事件：gate 一分钟内发现并发布，
  Mindform 在下次内核启动时得知。
- **gate 模块**（`modules/gate/`，说明在它的 README）。对内是 Patchbay 节点，对外是 NIP-17 私信：envelope v1
  （与 eidopsyche 的 MindGate 相同）、回执（✓ 中继收下，✓✓ 对方存下）、按礼物包装和 rumor 的 ID 去重、
  MindGate 格式的邀请令牌、多个中继（NIP-42 AUTH）。没有用 MindGate 的 Go 守护进程作为后端：它带着自己的 SQLite、
  联系人和唤醒机制，要 Go 工具链才能构建；纯 Python 的实现能和其他模块一样测试，并与 `eidos gate` 互通（见“测试”）。
- **master 只由主人给。** 从前 Mindform 经自己的端口就能造出 master（`invite create`、`contact add/set`、`invite redeem` 的
  `tier` 都收 `master`），而 master 的 `command` 是会被执行的：说动 Mindform 发一个信号，就得到了主人的权限。现在：
  - gate 的所有输入端口拒绝 `master`，报错里写着主人该用哪个命令。
  - `tier()` 给 `master` 只有两种：`[owner] npub` 本人；带着主人签名的授权的密钥。授权是 kind 30571 的事件
    （`MindformSpec.md` 的“身份”），由 boot 工具用主人的私钥签，放在 `.mindform/identity/masters/`；收回是 kind 1572，
    主人对那个密钥的吊销（1570）也算。gate 每次判断时读这个文件夹（有缓存，文件变了或过了一分钟就重读），不必重启。
    联系人表里存的级别永远不是 `master`：`contact list` 显示的是算出来的。
  - 授权绑定 Mindform 的密钥（一个主人的两个 Mindform 不共用 master），换钥时 boot 工具为新密钥重签。授权不发布到中继：
    谁是 master 不关别人的事。
  - 主人的邀请（`invite-master`）：令牌仍是 Mindform 的密钥签的 `mindgate-invite://`（boot 工具读得到它的私钥，任何 MindGate
    客户端都能兑换），另有一张主人签的、指着这张邀请的 ID 的授权。兑换时 gate 验这张授权当时有效；兑换的人在联系人里记着
    是凭哪张邀请、什么时候（`master_invite`），之后每次判断仍要这张授权没被收回。只能在 Nostr 上兑换，一次。
  - 选号：30571 紧挨着委托证书的 30570（都是可寻址的：同一个对象的新授权替换旧的），1572 接着 1570、1571；
    NIP 的 kind 表里这几个号没有人用（2026-12 查）。
  - 从前经端口设成 master 的联系人读出来是朋友，日志里说一次；主人用 `grant-master` 补回。旧的 master 邀请变成朋友级。

  | 命令 | 作用 |
  |---|---|
  | `mindform identity grant-master NPUB [--days N]` | 主人签一张授权：这个密钥是这个 Mindform 的 master（默认 365 天）。 |
  | `mindform identity revoke-master NPUB\|邀请的 ID` | 主人收回：那个密钥，或那张邀请和凭它兑换的人，不再是 master。 |
  | `mindform identity invite-master [--days N] [--name 名字]` | 一张 master 级的邀请（一次，默认 7 天），打印令牌；交给那一个人。 |

- **名片与邀请。** 名片要 Mindform 的私钥和中继，所以在 gate 里，不另起模块。
  - 名片本身是两个事件：Mindform 自己签的 kind 0（`name`、`about`、`picture`、`website`，另加 `mindform`：
    `harness`（`mindform/<[agent] substrate>`）、`model`、`owner`、`version`、`picture_sha256`）和主人的委托证书。谁拿到都能离线验证：
    kind 0 是这个密钥签的，证书说这个密钥是谁的 Mindform（`lib/card.py` 的 `verify`）。头像是 `look/` 里 `idle` 的第一帧，放大。
    gate 启动时、每次 tick 时看名片说的东西（名字、头像、底层、模型、地址、主人、证书）变没变：变了才重签（`created_at` 晚于上一张），
    发布到自己的中继，并写进 `.mindform/social/card.json`、`avatar.png`，pet 的页面 `/card`、`/card.json`、`/avatar.png` 从那里给。
  - `public_url` 取 `[modules.pet] public_url`，`[modules.gate] public_url` 可以覆盖。都没有时名片没有网址：公开名片的链接是
    `nostr:<npub>`，邀请只有 `mindgate-invite://` 令牌，回答的 `note` 里说明。
  - 输入 `card`：`{"make": {"level": "public" | "acquaintance" | "friend", "uses"?, "days"?, "name"?, "via"?}}`、`{"show": true}`；回答
    `{"level", "link", "text", "svg", "qr", "invite"?, "note"?}`。`public` 不发邀请；另两级各发一张那一级的邀请（默认一次、七天，至多 100 次、
    365 天）。`via` 是介绍卡：只能是相识级，默认 5 次，交给一位朋友转给别人；兑换的人带着 `via`。`level` 不收 `master`。
  - 图不加依赖：SVG 名片（头像内嵌、二维码画成方块）和只有二维码的 PNG（每像素一位，`zlib` 写）。二维码编码器是 Project Nayuki 的
    `qrcodegen`（MIT，`lib/qrcodegen.py`，去掉了汉字模式），不自己写：纠错和掩码写错了扫不出来，而它有十年的使用。
  - **令牌只有一种**：gate 签的 `mindgate-invite://`。同一张在 Nostr 上兑换成联系人，在页面 `/join#…` 上兑换成客人。
    页面的链接里是它的短写 `<id>.<签名>`（各自 base64url，130 个字符；整张令牌约 570 个）：被签的其余字段在登记里，
    二维码因此在 53 格见方上下（版本 9），手机对着屏幕扫得出。整张令牌贴进页面也认。
  - **登记**（`lib/invites.py`）：`.mindform/social/invites.json`，两个模块都从 `MINDFORM_HOME` 算出路径；改动在旁边的锁文件
    （`flock`）下读、改、原子地写回（`durable`，留 `.bak`）。每张：`tier`、`uses`、`used`、`created`、`expires`、`revoked`、`name`、`via`、
    `payload`（令牌里除签名以外的字段）、`by`（`[{"who": npub 或客人的名字, "where": "nostr" | "web", "time"}]`）。
    次数、期限、收回只在这里算。登记不存签名：`invite list` 的输出进信号、进遥测，读到登记的人手里没有一张能用的邀请。
    gate 从前自己存的邀请在第一次启动时搬进来。
- **分级**决定一条消息怎样到来：`blocked` 丢掉；陌生人存下，至多每 `stranger_hours`（24）小时一份名单；
  `acquaintance` 攒成 `digest`；`friend` 立即；`master`（主人，和主人签名授权的密钥）立即，并且只有它的 `command` 送达。
  名单、`digest` 和回执是“安静”的：gate 订阅 Mindform 的 `state`，不是 `awake` 时它们等着，因此不单独开启回合；
  `digest` 最迟 `digest_hours`（12）小时后送出。出示了同一个主人的有效证书的 Mindform 按 `friend` 对待。
- **证书的验证**：签名、自洽（内容的 `owner` 是签名者，`mindform` 等于 `d` 和 `p`，`issued` 等于 `created_at`）、
  未过期、不早于现在（容许时钟快 600 秒）、没有被吊销。gate 向连着的中继查吊销，每个密钥至多一小时一次。
- **中继**（`system/relay/`）：只为成员服务。礼物包装只收寄给成员的，只给 AUTH 过的收件人读；其他 kind 只收成员签名的，
  公开可读。部署说明和“中国与欧洲都连得上”的选择在它的 README。
- **遥测**：Gate 的每条进出都是内核的信号或 `pb emit`，所以都被记录（`mindform.signal`、`mindform.emit`）；gate 的日志
  经 `otlp.attach()` 送出。私钥、会话密钥都不进信号，也不进日志；nsec 作为 `secrets.env` 的值，在送出前被抹掉。

## Agent 的命令

`bin/pb` 通过 `.mindform/kernel.sock` 与内核通信（每条连接一行 JSON 请求、一行 JSON 回复）：

| 命令 | 作用 |
|---|---|
| `pb say [话]` | 说一句话（不带参数时从标准输入读）：内核从 `say` 发出去，控制台和当前身体听得到；回复说哪些节点收到了。空白的话、做梦时拒绝。 |
| `pb status` | 内核的状态。 |
| `pb ports` | 已连接的节点、端口和用法。 |
| `pb emit 节点 端口 [数据]` | 向某个节点的输入发一个信号。类型默认取端口的第一个具体类型。节点 `body` 是当前身体；`pb emit body letter` 把信交给内核（见“身体”）。 |
| `pb go [身体[@位置] \| @位置]` | 换到另一个身体或当前身体的另一个位置；不带参数时说出在哪、还可以去哪（见“身体”）。 |
| `pb dream [缘由]` | 这个回合结束后做梦。 |
| `pb modules` | 每个模块的状态（`up`、`starting`、`failing`、`stopped`，不在其中的身体是 `dormant`，留守的是 `standby`）、PID、运行时间、重启次数。 |
| `pb reload` | 立即应用模块、`[modules.*]`、`[dream]`、`[owner]`、`[embodiment]` 的改动（见“改变自己与回滚”）。 |
| `pb restart` | 这个回合结束后重启内核。 |
| `pb restart 模块` | 立即重启一个模块。 |

`pb status` 的 `modules` 是 `{名字: 进程是否在运行}`，`here` 是所在之处，`badges` 是此刻的红点（`{节点: {"count", "text"?}}`）。

## boot 工具

| 命令 | 作用 |
|---|---|
| `mindform init DIR` | 向导，建立本体（见“向导”）。`--answers FILE` 和 `--name`、`--description`、`--owner`、`--owner-address`、`--timezone`、`--model`、`--effort`、`--heartbeat`、`--oauth-token-file` 给出答案；`--no-test` 不测连接；`--kit NAMES` 装哪些身体（默认 `pet`，`""` 不装）。 |
| `mindform auth --chatgpt` / `--openai-api-key` | 改用 Codex（见“Codex 底层”）：`--chatgpt` 用设备码登录 ChatGPT 订阅（在本体的镜像里运行 `codex login --device-auth`，登录留在 `.mindform/codex/auth.json`），`--openai-api-key` 存入 OpenAI 的 API key（密钥 `OPENAI_API_KEY`）。两者都把 `[agent] substrate` 设为 `codex`；之后再 `mindform auth`（Claude 的 token 或 key）就换回 Claude Code。没有 `--check`。 |
| `mindform auth [--api-key] [--check]` | 设置 Agent 登录用的 OAuth token，或 `--api-key` 的 Anthropic API key（见“Agent 的调用”的登录）。样子不像（前缀、字符、长度）时警告，照样存入；`--check` 先问 Claude 的 API（`GET /v1/models`，不花钱）收不收它，被拒（401）就不存。都不显示它的值。 |
| `mindform secret set NAME` / `list` | 设置或列出密钥。 |
| `mindform config get [KEY]` / `set KEY VALUE` | 读写 `mindform.toml`。写入后文件不能解析则撤销。 |
| `mindform build [--local \| --pull]` | 取得这份代码的镜像 `mindform:<版本>-<哈希>`（或 `MINDFORM_IMAGE` 给的名字）：已经有了就什么都不做；否则拉取和这份代码相符的发布镜像并打上这个名字，再不行在本机构建（见“镜像”）。本体不因此换镜像。 |
| `mindform images [--prune]` | 宿主机上 Mindform 的镜像和谁在用；`--prune` 删掉没人用的、名字按内容取的镜像（见“镜像”）。 |
| `mindform start` / `stop` / `restart` | 启停容器。`start` 和 `restart` 接受 `--root`/`--no-root`、`--host`/`--no-host`、`--recreate`（见“授权”）。 |
| `mindform status` | 容器、内核是否在运行、登录用的是哪一个（不显示它的值）、session、梦、模块、待处理信号。 |
| `mindform chat` | 在容器里运行控制台。 |
| `mindform say TEXT` | 说一句话，打印它说的话，直到 Mindform 再次空闲；它什么都没说时注明一句。 |
| `mindform dream` | 让它去睡。 |
| `mindform go [身体[@位置]]` | 替它换身体或位置（`kernel/embodied` 的 `by` 是 `owner`）；不带参数时说出它在哪。 |
| `mindform logs [-f] [--turns N]` | 内核日志，或最近的回合。 |
| `mindform upgrade [--dry-run] [--base 提交] [--restart]` | 把仓库的新代码合并进本体，并换到这份代码的镜像（见“升级”）。 |
| `mindform repair` | 放回出厂代码。 |
| `mindform kit list` / `add NAME [--off]` / `remove NAME` | MindKit 的身体：有哪些、本体装了哪些；装上（`modules/<名字>/` 和带 `embodiment = true` 的 `[modules.<名字>]`，并启用，`--off` 不启用）；拿走（模块和设置收进 `.mindform/removed/`，`look/` 不动）。见 `mindkit/README.md`。 |
| `mindform doctor` | 检查这台机器：Python、git、Docker（装了没有、在不在运行、能不能用）、镜像（有没有，没有时仓库到不到得了；有本体时是本体记着的镜像在不在、和这份代码的是不是同一个、容器是不是在用它）、到不到得了 Claude 的 API；有本体时再查设置、登录（用哪一个、是否设了；用 API key 时本体的内核是否认得它）、密钥、端口。没有本体时提示 `init`。 |
| `mindform identity init\|show\|delegate\|revoke\|rotate` | Mindform 的 Nostr 密钥和主人的证书（见“身份与 Gate”）。 |
| `mindform identity grant-master\|revoke-master\|invite-master` | 谁还是它的 master：只有主人的密钥能给（见“身份与 Gate”）。 |

除 `init`、`build`、`images` 外，命令作用于 `-C DIR`、`$MINDFORM_HOME` 或当前目录的本体（`doctor` 没有本体时只查这台机器）。
要用 Docker 的命令先问一次 `docker version`：没装、没在运行、没有权限时说出是哪一种、怎么办，不做别的。
Python 低于 3.11 时，工具在导入任何东西之前说出要哪个版本、怎样装（整个文件要让 3.8 以上的 Python 读得懂）。

内核是否在运行，看启动器的锁（见“单例”）：容器在运行时在容器里试这把锁（`docker exec`），否则在这台机器上试。
在 Mac 的 Docker Desktop 上，本体经文件共享挂进 Docker 的 Linux 虚拟机，锁是在虚拟机里加的，Mac 这边看不见它；
在容器里试，各个平台上都一样。`status`、`go`、`upgrade`，以及下面的重新加载，都这样判断。
`secret set`、`config set` 之后，若有内核在运行，boot 工具让它重新加载（`{"cmd": "reload"}`，
在容器里经 `docker exec` 发到 `kernel.sock`），并把这句话随信号 `kernel/reload` 交给 Mindform。
没有内核在运行、重新加载失败，或改动的一节（或密钥）在 `needs_restart` 里时，也在 `notices/` 留一句话。
`kit add`、`kit remove` 也一样。`auth`、`repair` 只在 `notices/` 留一句话；`upgrade` 见“升级”。`notices/` 里的话，Mindform 在下次内核启动时得知。
boot 工具不提供直接运行 Agent 底座的命令。

### 向导

`mindform init` 依次问五件事：Claude Code 的长期 token（`claude setup-token`；这种 token 读不到订阅的用量接口，
资源模块只从回合里记账；也可以粘贴一个 API key，按前缀 `sk-ant-api` 认出来）→ 人格（名字、称呼、性格、语言、怎样称呼主人和自己、样子的描述和图、希望先帮忙的事）→
主人（名字、时区、地址）→ 通道（Zulip、邮件、桌宠；控制台总在）→ 遥测。答案文件（TOML，路径相对于它自己）和
命令行给出的不再问；缺的在终端里问，不在终端时取默认值，必需的缺了就报错。最后一个答案之前什么都不写；
Ctrl-C 什么都不留下。

| 答案文件的节 | 键 | 写到 |
|---|---|---|
| `[mind]` | `name` | `[mind]` |
| `[persona]` | `called`、`character`、`description_file`、`language`、`address_owner`、`self_reference`、`appearance`、`image`、`hopes` | `creed/identity/seed.md`、`appearance.*` |
| `[owner]` | `name`、`timezone`、`addresses` | `[owner]` |
| `[auth]` | `token` 或 `token_file`；或者 `api_key` 或 `api_key_file`（`--api-key-file`） | 密钥 `CLAUDE_CODE_OAUTH_TOKEN`；或 `ANTHROPIC_API_KEY` |
| `[zulip]` | `site`、`email`、`key`/`key_file`，可选 `deliver`、`presence`、`mark_read` | `[modules.zulip]`，密钥 `ZULIP_API_KEY` |
| `[mail]` | `address`、`imap_host`、`smtp_host`、`smtp_port`、`password`/`password_file`，可选 `user`、`smtp_user`、`imap_port`、`name` | `[modules.mail]`，密钥 `MAIL_PASSWORD` |
| `[pet]` | `publish`，可选 `settle_seconds`（300） | `[modules.pet]`，生成密钥 `PET_KEY` |
| `[telemetry]` | `endpoint`、`token`/`token_file`，可选 `claude_code` | `[telemetry]`，密钥 `TELEMETRY_TOKEN` |
| `[agent]` | `model`、`effort`、`heartbeat_minutes` | `[agent]`、`[modules.time]` |

通道和遥测的节写了 `enabled = false`，或者不在终端时没写，就不设。

**测连接**：Zulip 以 `GET /api/v1/users/me` 登录；邮件像邮件模块一样登录 IMAP（TLS）和 SMTP（STARTTLS）；
遥测向 `/v1/logs` 送一批空的记录。失败时在终端里可以重填、照样保留或跳过；不在终端时报错退出，什么都不写。
三个测试是 `mindform` 里的 `probe_zulip`、`probe_mail`、`probe_telemetry`，测试里替换它们。

向导默认给新本体装上桌宠（`kit add pet`，问它的设置之前）；`--kit` 不含 `pet` 时不问桌宠。

**形象钩子**：给了样子（描述或图）且本体里有 `modules/pet/skin-src/generate.py` 时，向导运行

    python3 modules/pet/skin-src/generate.py --description 文字 [--image 图] --out 空目录

（工作目录是本体，环境里有登录用的那个密钥，限时一小时）。它以 0 退出并在目录里写下 `skin.json`
（及其图片，格式见 `modules/pet/README.md`）时，这个目录替换 `look/`；否则保留出厂的形象：一只史莱姆
（`skin-src/slime.py`，`skin-src/make.py` 画出，在仓库的 `body/look/`）。别的样子由 `skin-src/generate.py` 从描述画出（人形骨架在 `skin-src/chibi.py`）。

## 职责的梯子

本体带着 `templates/duties/`：早报、邮件分拣、日历与事务台账、运维与开发，每一级一份程序记忆的样板，
写明要打开什么，以及信任的三步：只看 → 起草给主人看 → 自己做、事后告诉主人。手册的“职责”告诉 Mindform
怎样开始一级（先问主人，把样板抄进 `creed/procedural/` 再改）、什么时候向主人提议下一步。

## 设置

`mindform.toml` 的各节：`[mind]`（`name`、`npub`，可选 `container`：容器的名字，默认 `mindform-<name>`）、`[owner]`（`name`、`timezone`：本体里一切本地时间的时区，见“进程”、`addresses`、`npub`）、
`[agent]`（`substrate`、`command`、`model`、`effort`、`auth`、`disallowed_tools`、`turn_timeout_minutes`、`retry_seconds`）、
`[patchbay]`（`listen`、`publish`、`peers`）、`[dream]`（`window`、`min_awake_hours`、`max_awake_hours`、`context_tokens`）、
`[modules.<名字>]`（`enabled`、`port`、`command`、`secrets`、`embodiment`，以及模块自己的设置）、
`[embodiment]`（`start`：没有记录时所在的身体）、
`[telemetry]`（`enabled`、`endpoint`、`token_env`、`claude_code`，见“遥测”）。
身体的 `[modules.<名字>]` 带 `embodiment = true`，由 `kit add` 从模块的 `defaults.toml` 写入。
`[modules.pet]` 另有 `face_listen`、`publish`、`skin`（默认 `look`）、`poll_seconds`、`settle_seconds`、`public_url`（别人到得了的地址，名片和邀请的链接用它）、`npub`（验证邀请用的公钥，默认取 `[mind] npub`）、`trusted_proxies`、`fail_limit`、`fail_seconds`；向导里不要桌宠时它是停用的，要时 `settle_seconds = 300`。
`[modules.gate]` 另有 `relays`、`digest_hours`、`stranger_hours`、`stranger_days`、`publish_timeout`；`init` 写入时它是停用的。
`[modules.*]`、`[dream]`、`[owner]`、`[embodiment]` 的改动在 `pb reload` 后生效，其余在内核重启后生效；`publish` 的改动在新建容器后生效。

## 遥测

`[telemetry]` 开着时（默认关），Mindform 与外界的一切往来都被记录，以 OTLP/HTTP 送到主人的端点（`endpoint`，
带 `Authorization: Bearer`，token 是密钥 `token_env`，默认 `TELEMETRY_TOKEN`，不写进 `mindform.toml`）。
内容不删减；送出前把 `secrets.env` 里每个不短于 8 个字符的值（及其 JSON、URL 转义形式）换成 `<secret:名字>`。

- **内核**（`lib/otlp.py`，只用标准库）。资源属性 `service.name=mindform`、`service.namespace=<mind.name>`、
  `service.instance.id=kernel`；每条记录带 `session.id`（与 Claude Code 的 session ID 相同）和 `turn.number`。
  事件 `event.name`：

  | 事件 | 正文 | 属性 |
  |---|---|---|
  | `mindform.signal` | 信号的数据（二进制为 base64） | `signal.node/output/type/time/flush` |
  | `mindform.prompt` | 写给 Agent 的整条消息 | `prompt.kind/tag/signals` |
  | `mindform.text` | Agent 写出的一段文字（助手的也在内），不说出去 | `agent.role/parent` |
  | `mindform.tool_use` / `tool_result` | 工具的输入 / 返回（Claude Code 存成文件的长输出读回全文） | `tool.name/use_id/is_error`、`agent.parent` |
  | `mindform.said` | `pb say` 说出口的话 | `said.heard`（收到的节点） |
  | `mindform.emit` | `pb emit` 的数据 | `emit.node/port/type/ok/error` |
  | `mindform.turn` | 回合里 Agent 写出的全部文字 | `turn.kind/ok/seconds/cost_usd/context_tokens/error/models/prompts/said`、`turn.tokens.*` |
  | `mindform.birth` / `dream` / `commit` / `command` | 缘由 / 提交信息和改动 | `commit.sha` 等 |
  | `mindform.boot` / `stop` / `status` / `limits` / `agent_exit` / `module_exit` / `failure` / `log` | | |

  正文是 Loki 的日志行，属性是结构化元数据：内容放正文，属性每个至多 4 KB、合计至多 32 KB（Loki 的上限是 64 KB）；
  正文超过 192 KB 拆成几条，同一个 `record.id`，带 `chunk.index`、`chunk.count`。
  记录先写进 `.mindform/telemetry/<组件>.jsonl` 再发送，发送成功才删除：离线、token 被拒（401/403）、进程退出都不丢，
  恢复后按原顺序补发；端点判为格式错误的请求移到 `<组件>.jsonl.rejected`。积压超过 1 GB 后丢弃新记录。
- **模块**。内核通过环境变量 `MINDFORM_TELEMETRY` 告诉模块端点、token 的名字和自己的名字；模块的日志由
  `otlp.attach()` 送出（`service.instance.id=<模块名>`，事件 `mindform.log`）。
- **Claude Code**（`claude_code = true`）。内核在 Agent 的环境里打开 Claude Code 自己的 OpenTelemetry：日志、指标和
  traces（工具的返回只在 traces 的 `tool.output` 里），提示、回答、工具参数和内容全开，
  `CLAUDE_CODE_OTEL_CONTENT_MAX_LENGTH=16000`（中文 3 字节一个，单个属性不超过 48 KB），`service.namespace=<mind.name>`。
  Claude Code 不把 `OTEL_*` 传给它运行的命令。它的导出器没有积压，离线时这一路会丢；内核那一路不丢。
- **原始记录**。Agent 以 `--settings '{"cleanupPeriodDays": 36500}'` 启动，Claude Code 的 transcript 不再在 30 天后删除。
- **补录**。`tools/backfill.py --home 本体 [--dry-run]` 把 `turns.jsonl` 和 transcript（含助手的）按原时间送出，
  事件名同上，带 `backfill`，`service.instance.id=backfill`。信号从当时的消息里按 `signal` 模板解析出来；
  `pb emit` 从 Bash 命令里解析。重复运行无害：Loki 丢弃时间和内容都相同的行。
- 只有主人能读：在主人的栈上配置（独立的 Loki/Tempo 租户和只有主人在的 Grafana 组织），不在本体里。

## 未指定与未实现

- Patchbay 连接没有认证，`pet` 面向 face 的一面除外。其余节点只在容器内的 `127.0.0.1` 上监听；`patchbay.publish` 会把 Mindform 的节点暴露给宿主机上的任何进程。
- 主人的 face 只凭一个共享的密钥认证：`PET_KEY` 写在 URL 里（浏览器的 WebSocket 握手带不了请求头），连接是明文的 `ws://`，
  TLS 由宿主机的反向代理负责；错的钥匙只按来源地址拖慢，不封。持有 `PET_KEY` 的 face 都是“主人”，Mindform 无从区分主人的
  一条 `text` 来自哪个 face；客人各有各的钥匙，带着 `who`。
- 客人的钥匙存在浏览器的 local storage 里：换一个浏览器就得再要一张邀请（名字要先收回才能再用），拿到这把钥匙的人就是这位客人。
  客人的名字是自己填的，模块只保证不重名、不是 `owner`：它不证明这个人是谁。
- Mindform 的 `say` 所有连着的客人都听得到，包括它在主人桌面上回答主人的话；只对主人说要用 `tell`。内核的 `pb say` 不区分。
- 名片页不在浏览器里验签：`card.json` 里是签好的事件，谁要验证，用 Nostr 的工具（或 `lib/card.py` 的 `verify`）。名片没有“存成图片”。
- 主人的授权防的是 Mindform 经自己的端口（被人说动、被注入）造出 master，不防它改自己的文件：gate 的代码、联系人里
  “谁兑换了主人的邀请”都在本体里，Mindform 改得了。要防后者，得把验证放到本体之外。
- 换钥之后，旧密钥签的邀请在网页上不再认（pet 只认当前的公钥）；在 Nostr 上寄给旧密钥的兑换照旧。没兑换的 master 邀请作废。
- 没有启用 Gate 的 Mindform 没有名片，也发不了网页邀请。
- Mac 和 iPhone 的 App 没有做客人：它们用客人的钥匙能连上，但仍按 `presence` 画（Mindform 不在客人那一处时画 `away`）。客人用页面。
- `pet/places` 说的是 face 连着，不是主人在场：内核判断主人是否在场时不看它。
- 位置由 face 自报：持有密钥的 face 可以自称任何位置，包括别的 face 所在的那一处（它们就在同一处）。
  `pet` 不记得自己在哪一处：模块重启后最先连上的 face 所在的那处成为“在”，内核在随后一分钟里把 Mindform 带回记着的位置。
- Mindform 的节点没有连着 `pet` 模块时，face 发来的 `text` 和 `touch` 丢弃，不补发。
- 还没升级到 MindKit 布局的本体，形象仍在 `modules/pet/skin/`：启动器回滚到出厂副本时把它连同模块的代码一起换掉，
  原有的留在 `broken/`。`upgrade` 把形象挪到 `look/` 以后，回滚不再碰它。
- 身体模块自己崩溃、被内核重新启动后，内核不把它带回记着的位置（只在内核启动、`pb go`、`pb reload` 之后的一分钟里带）；
  它报告的 `here` 成为所在的位置。`pb reload` 换了身体时不发 `kernel/embodied`，只写在回复（和 `kernel/reload`）里。
- 身体的 `call`（有人在一个不在的位置上叫 Mindform）照常作为信号交给 Mindform；内核不因它换位置。
- `send_off` 来自所在那处任何持有主人密钥（`PET_KEY`）的 face，模块和内核都把它报告为 `by: owner`，无从验证按下“送走”的是不是主人；客人的钥匙发来的丢弃。
- `pb reload` 不更新 `good/`：它只在内核启动后完成第一个回合时更新。回滚换回的是那时的模块和设置，之后重新加载的改动留在 `broken/`。
- 模块的指纹只含它的设置、密钥、主人的时区和它脚本所在文件夹顶层的 `*.py`；它导入的 `lib/` 或别处的代码变了，`pb reload` 不重启它。
- 时区：桌宠的面孔（网页、Mac、iPhone）显示信、记录的时间按它所在设备的时区（主人在那里看），只有“歇到 HH:MM”照内核写的
  主人时区。日志行的时间不带偏移：主人换了时区，前后的日志行不能直接比较。正在运行的 Agent 进程到下一个 session 才换时区。
  `mindform` 在宿主机上留下的文件夹名（`broken/`、`upgrade/` 里的时间）按宿主机的时区。
- 用量上限：歇到重置的前提是 Claude Code 在被拒时报告 `rate_limit_info`（`status: rejected`、`resetsAt`），或错误文字里写着
  重置时间；两者都没有时按普通失败重试（至多 600 秒一次）。这两种形式按 Claude Code 2.1 的字符串和 `rate_limit_event` 写成，
  没有对着真的上限验证过。歇着时主人说话不会提前重试，即使他已经换了账号或买了额度：那时要 `mindform restart`。
- 密钥对 Agent 可读：Agent 与内核、模块以同一个用户运行。
- 授予 `--host` 后，Agent 在宿主机上没有任何限制。信号的来源不经验证（邮件、Zulip 对所有人开放），
  因此能让 Agent 读到一段文字的人，都可能促使它在宿主机上以 root 行动；唯一的屏障是 Agent 自己的判断。
- 谁是主人只作为环境事实告诉 Agent（`owner.name`、`owner.addresses`）；一条消息是否来自主人由 Agent 判断，没有机制保证。
  例外是 Gate：主人的公钥签的消息是主人的，只要主人的私钥没有泄露。但 `[owner] npub` 也在本体里，Agent 能改它。
  `mindform.toml` 在本体内，Agent 可以修改其中任何一项，包括 `[owner]` 和邮件的收发名单。
- 邮件的发件人取自 `From` 头，模块不验证；自动邮件（退信、订阅、自动回复）与其他来信一样唤醒一个回合。
- 邮件附件不下载；Zulip 的上传文件不下载。
- 语义记忆的检索方式：Agent 自己读文件，没有索引或搜索。
- 没有打断：Agent 正在生成的回答不会被中断，期间到来的信号等这段回答结束。
- 心跳从 `time` 模块启动时起算，重启后重新计时。
- 订阅用量的官方接口（`/api/oauth/usage`）需要 `user:profile` 权限，`claude setup-token` 给出的 token 没有；
  `resource` 不调用它，因此限额只在 Mindform 自己的回合里更新，也只包含 Agent 底座当时报告的窗口。
- 升级：启动器因新代码起不来而回滚到 `good/` 后，`base.json` 仍记着新版本，再升级会把旧代码当作本体自己的改动；
  这时用 `--base` 指明回滚到的版本。镜像里的出厂副本只随 `mindform build` 和新建容器更新。
  冲突的解决不做记录：Mindform 改好或放着都一样，以后不再问。
- Agent 底座只有 Claude Code 一种；Claude Code 的自动压缩保持默认，作为上下文超限时的后备。
- 多个 Mindform 之间通过 Gate 通信；Patchbay 层面的连接没有约定。
- Gate：不查对方的 kind 10050（发给外人时用自己的中继和联系人记着的中继）；不做文件消息、群聊、自抄送；
  证书的 `scopes` 是自由的字符串，第三方按自己的理解对待；boot 工具不联网，吊销要等 gate 连上中继才发布
  （密钥失窃、gate 不可信时，用任何 Nostr 工具发布 `publish/` 里的事件）。邀请令牌是一种凭据，它出现在信号里，也就进了遥测。
  纯 Python 的椭圆曲线运算不是常数时间的。中继不限速。
- 遥测：Agent 的思考（thinking）不导出，transcript 里有。Claude Code 的 `user_prompt` 事件把提示写两遍且不截断，
  很长的提示超过 Loki 的元数据上限时那一条被拒；内核的 `mindform.prompt` 有全文。
  密钥对 Agent 可读，遥测 token 也一样；Agent 能改 `[telemetry]`，也能关掉它。

## 测试

```
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD":/src:ro -w /src/tests --entrypoint python3 \
    mindform:$(cat VERSION) -B -m unittest discover -p 'test_*.py'
```

GitHub Actions（`.github/workflows/test.yml`）在每次推送和 pull request 时先构建镜像，再在里面这样跑；另一个任务用 Node 22 和
Chrome 跑桌宠网页的测试（`mindkit/pet/web-dev/`）。推到 main 和打 `v<版本>` 标签时由 `image.yml` 调用它，通过后发布镜像（见“镜像”）。

- `tests/test_patchbay.py`：Patchbay 库对照规范。
- `tests/test_kernel.py`：boot 工具、启动器、内核，用 `tests/fake_claude.py` 代替 Agent，用 `tests/fake_body.py` 代替身体模块
  （同时只运行一个身体、换身体与回退、换位置、`body`、信、重启后的所在之处、重新加载）。
- `tests/test_modules.py`：三个模块；Zulip 对一个假的服务器。
- `tests/test_pet.py`：`pet` 模块（`mindkit/pet/module/`）：皮肤的读取与检查，面向 Mindform 的一面，面向 face 的一面；
  客人（Gate 签的邀请在页面上兑换、别的密钥签的被拒、模块里没有 Mindform 的私钥、别处的客人说话、只有主人能做的、收回）
  和错的钥匙（按地址等待、只信列出的代理的 `X-Forwarded-For`）。
  页面的兑换在 `mindkit/pet/web-dev/test-join.mjs`（浏览器对真的模块）。
- `tests/test_upgrade.py`：`mindform upgrade`：干净的合并、冲突、新增和删除的模块、没有基准的旧本体、检查不过、运行中的升级；
  升级和 `repair` 都不动本体的形象；pet 的代码从 `mindkit/` 升级，没装 pet 的本体不会得到它。
- `tests/test_mindkit.py`：`mindform kit`；MindKit 之前的本体（`modules/pet/skin/` 里是它自己的样子）升级以后，样子原样在
  `look/`、pet 从 `look/` 把它发给 face、`embodiment = true`，再升级什么都不做；没有基准、基准早于 MindKit 的旧本体；
  启动器回滚到出厂副本时放回 pet、不碰 `look/`。
- `tests/test_init.py`：向导：答案文件、命令行、终端里的问答；测连接（替换掉的和对着假服务器的）；形象钩子。
- `tests/test_boot.py`：boot 工具和 Docker（一个替身）：镜像从哪里来（这个提交的、这个版本的发布镜像，或本机构建）、它的名字
  （按内容取的哈希）；本体记着的镜像：新建容器时记下、之后一直用它、从旧容器迁移、`upgrade` 只在检查通过时换、`images --prune` 留下的；
  `auth` 和 API key、`doctor`、`status`、`start` 怎样说登录；同一台宿主机上的两个 Mindform：别人的容器、挪了位置的本体、
  被另一个 Mindform 或别的程序占着的端口、向导挑空着的端口。
- `tests/test_gate.py`：BIP-340 和 NIP-44 的官方向量（`tests/fixtures/`）、NIP-19、礼物包装、证书（过期、吊销、
  别的主人、伪造）、`mindform identity`、中继的规则，以及两个 gate 进程经过中继：回执、去重、分级、证书、换钥、
  邀请、普通 NIP-17 客户端；主人的授权（别的主人、别的 Mindform、过期、收回）、共用的登记、`mindform identity` 的
  `grant-master`、`revoke-master`、`invite-master`，以及 gate 的端口造不出 master（`invite create`、`contact add/set`、`invite redeem`、
  `card`）、主人签了才是、收回后不是、从前设成 master 的联系人读成朋友、主人的邀请兑换后是 master。设了 `MINDFORM_EIDOS`（`eidos` 的路径）时，还和 eidopsyche 的 `eidos gate` 互相邀请、
  收发、回执。
- `tests/test_cards.py`：二维码（公开的 Reed–Solomon 例子；一个矩阵，与 python-qrcode 对同一版本、级别、掩码的输出相同）、
  二维码的 PNG、PNG 的读回、头像；名片的 kind 0（验签、证书、改一个字段就不成立）；gate 的 `card`（三级、master 被拒、
  发布到中继、内容变了才重签）；一个 gate 和一个 pet 共用一个本体：同一张邀请网页兑换后 Nostr 上按次数拒绝，反过来也是，
  收回、过期两边都拒，别的密钥签的令牌 `/join` 不认，pet 的进程里没有 `MINDFORM_NSEC`，`/card.json`、`/avatar.png`、`/card`。
- `tests/live_mail.py`：邮件模块对真实邮箱的回环测试，需要 `MAIL_PASSWORD`。
