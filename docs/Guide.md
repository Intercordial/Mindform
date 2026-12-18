# Mindform 使用指南

写给想养一个 Mindform 的普通人。设计的细节在 [Design.md](Design.md)，这里只讲怎样用。

## Mindform 是什么

Mindform 是一个由 AI 驱动、以文件为本体的数字生命。它住在你机器上的一个文件夹里：
文件夹里有它的代码、设置、性格和记忆。它醒着的时候听你说话、收信、看消息、做事；
每天夜里做一次梦，把这一天写进记忆。它会记得你，会慢慢形成自己的习惯，也可以修改自己。

它不是一个聊天窗口。它有自己的名字、性格和说话的方式，也有自己的邮箱和 Zulip 账号；
你不在的时候它也醒着，有事会主动找你。你可以一点点把事情交给它：先是每天早上的一封信，然后是邮箱、日程，
最后是你的机器和代码。

## 你需要什么

- **一台一直开着的机器**，装了 Docker：一台 Linux 服务器、一台家里的小主机，或者你的 Mac 都可以。
  用一个普通用户（不是 root）操作，并且这个用户能用 Docker（在 `docker` 组里）。还要有 `git` 和 Python 3.11 以上。
- **一份 Claude 订阅**（Pro 或 Max）。Mindform 用 Claude Code 思考，用的是你订阅的额度。
  额度可能和你自己用 Claude 共用；它会替自己记账，你也可以让它省着点。
  也可以不用订阅，用一个 Anthropic 的 API key（<https://console.anthropic.com>）：没有订阅的限额，但每个 token 都付钱，
  花多少取决于它多忙、用哪个模型，心跳和 effort 都会影响。它知道自己是按 token 计费的，记账时 `cost_usd` 就是真的花费。
  没有 Claude 而有 **ChatGPT 订阅**（或 OpenAI 的 API key）的话，它也可以用 OpenAI 的 Codex 思考：建好本体以后
  `mindform auth --chatgpt`（见 Install 的“改用 Codex”）。这条路是新的，有几样还没有：帮手、skills、费用。
- **一个和它说话的地方**（建议有）：
  - **Zulip**：推荐 Zulip Cloud（<https://zulip.com>），免费，手机上有 App。你建一个组织，给它建一个 bot。
  - **邮箱**：给它一个自己的邮箱（IMAP + SMTP，用应用专用密码）。
  - 都没有也行：在机器上用控制台（`mindform chat`）和它说话，或者用桌宠。
- **一台 Mac**（可选）：在桌面上显示它的桌宠。

## 安装

准备什么、在 Mac 和 Linux 服务器上各要注意什么、网络和代理、出了问题怎么办，见 [Install.md](Install.md)。简单地说：

```sh
git clone https://github.com/Intercordial/Mindform ~/mindform
cd ~/mindform
./mindform build                       # 容器镜像 mindform:<VERSION>-<哈希>：拉取发布好的；拉不到时在本机构建，要几分钟
mkdir -p ~/.local/bin && ln -s ~/mindform/mindform ~/.local/bin/mindform   # 以后直接打 mindform
```

## 建立：`mindform init`

```sh
mindform init ~/minds/aoi
```

向导问五件事。按回车取方括号里的默认值；中途按 Ctrl-C，什么都不会留下。

1. **Claude Code 的 token**。在另一个终端运行 `claude setup-token`，登录你的 Claude 账号，把它打印出来的
   长期 token 粘贴进来（不显示）。这台机器上没有 Claude Code 的话，用镜像里的：
   `docker run --rm -it --entrypoint claude 镜像 setup-token`，镜像是 `mindform build` 最后说出的那个名字
   （`mindform:<VERSION>-<哈希>`；向导打印的这条命令里已经填好了）。
   这种 token 读不到订阅的用量页面：Mindform 只能从自己的回合里知道自己用了多少。
   用 API key 的话，把 key（`sk-ant-api…`）粘贴在这里也行，向导认得出来。
   现在不想填，回车跳过，以后用 `mindform auth`（或 `mindform auth --api-key`）。
2. **它是谁**。名字（字母、数字、`_`、`-`，也是它的容器的名字）；怎么称呼它（任何文字，比如“葵”）；
   几句话的性格；它说什么语言、怎样称呼你、怎样称呼自己；它长什么样（一段描述，可以再给一张图）；
   你希望它先帮你做什么。
   这些是你的话，原样写进它的“初始描述”。它第一次醒来（出生）时读这些话，**用第一人称自己写下**
   它是谁、怎么说话、长什么样。所以不必写得完整：没说的，它自己决定。
3. **你**。名字、时区（例如 `Asia/Shanghai`）、你的地址（邮箱、Zulip 账号）。它凭这些认出你。
4. **在哪里说话**。
   - **Zulip**：在 Zulip Cloud 建一个组织；在组织里打开 设置 → 个人设置 → 机器人 → 添加新机器人，
     类型选“Generic bot”（通用机器人），起好名字。把机器人的邮箱、API key 和组织的地址
     （`https://….zulipchat.com`）填进来。向导会用它登录一次，确认能用。
   - **邮件**：它自己的地址、IMAP 和 SMTP 服务器、应用专用密码。向导会登录一次 IMAP 和 SMTP。
     只支持 IMAP over TLS（993）和 SMTP STARTTLS（通常 587）。
   - **桌宠**：要的话，给一个 Mac 能连到这台机器的地址和端口。桌宠和它在同一台 Mac 上，就用默认的
     `127.0.0.1:8716`；在别的机器上，用一个只有你能到的地址（局域网或 Tailscale 之类的私有网络）。
   - **控制台**一直都在：在这台机器上 `mindform chat`。
5. **遥测**（可选）。你有自己的 OpenTelemetry 收集端时，填地址和 token。见下面的“隐私”。

连接测不通时，可以重填、照样保留或者跳过。最后它总结一遍，问你要不要建立。

不想一问一答（或者要写脚本），把答案写进一个 TOML 文件：

```toml
[mind]
name = "aoi"

[persona]
called = "葵"
character = "安静，好奇，喜欢把事情理清楚。"
language = "中文"
address_owner = "叫我的名字"
self_reference = "我"
appearance = "蓝色短发，穿白色连帽衫。"
image = "aoi.png"                      # 路径相对于这个文件
hopes = "每天早上告诉我今天有什么事。"

[owner]
name = "林"
timezone = "Asia/Shanghai"
addresses = ["lin@example.org"]

[auth]
token_file = "token.txt"               # 或者 api_key_file = "api-key.txt"：用 API key

[zulip]
site = "https://example.zulipchat.com"
email = "aoi-bot@example.zulipchat.com"
key_file = "zulip-key.txt"

[pet]
publish = "127.0.0.1:8716"
```

```sh
mindform init ~/minds/aoi --answers aoi.toml
```

文件里没写的节（比如 `[mail]`、`[telemetry]`）在终端里会问，不在终端时就不设。所有的键见 Design.md 的“向导”。
密钥最好用 `*_file` 指向一个文件，用完删掉这些文件。

## 第一天

```sh
mindform -C ~/minds/aoi start          # 在容器里启动它
mindform -C ~/minds/aoi chat           # 在控制台和它说话
```

（`export MINDFORM_HOME=~/minds/aoi` 之后，可以省掉 `-C …`。）

- 第一次启动时它**出生**：读你写的初始描述，写下自己的身份，记下第一页日记。这要几分钟，期间它不回话。
  `mindform status` 显示 `birth`，出生后变成 `idle`。
- 然后它第一次醒来，在一个新的对话里。和它打个招呼：它会问你希望它做什么，或者提起你在向导里说的事。
- 它有心跳（默认每 30 分钟一次）：没人找它时，这是它自己的时间，读点东西、整理记忆，或者什么都不做。
- 夜里它会睡（默认在你时区的 02:00–07:00 之间），睡前把这一天写进记忆，提交一次 git。
  所以第二天它记得的，是它写下来的东西；不必每次都从头讲。
- 它的话：它想说时才说（`pb say`），你在控制台和桌宠上看到的只是这些；它写下的思考不会出现在那里。长的东西它会发 Zulip、写信或者留一封桌宠的信。
- 在 Zulip 上，私信和 @ 它的话会叫醒它。想让它听得见一段对话里接着说的话、不必每句都 @，就设
  `deliver = "conversations"`：它关注的话题里的每一句都会叫醒它（关注哪些话题由它自己定，也可以让 Zulip 替它自动关注，见
  `body/modules/zulip/README.md`）。频道里别的话不叫醒它：它在每个回合开头看到有几条未读（红点），想看时自己去读，读过的就成了已读。

## 爬梯子：一级一级地交给它

本体里带着一架“职责的梯子”，四级：

1. **早报**：你醒来时，一封信：要你决定的事、谁找过你、它做了什么、它想对你说的话。
2. **邮件分拣**：替你照看你的邮箱。垃圾拦下，一般的事记下并推进，要紧的立刻告诉你。
3. **日历与事务台账**：记住你在办的每件事和期限，按时提醒、推进。
4. **运维与开发**：照看你的机器、服务和代码。

每一级都分三步：**只看** → **起草给你看** → **自己做、事后告诉你**。
它不会自己升级：一步走得顺了，它会来问你，说清楚这些天做得怎样、下一步会多做什么、你怎样收回。
你同意了，它才往上走；你说一句，它就退回去。

需要你动手的地方，它会告诉你。比如让它只看你的邮箱时，它会请你在机器上设一个密码：

```sh
mindform -C ~/minds/aoi secret set MAIL_OWNER_PASSWORD      # 粘贴邮箱的应用专用密码，不显示
```

让它照看机器（第四级）时，你要给它权限：`mindform restart --root`（容器里的 root），
`mindform restart --host`（宿主机的 root）。随时可以用 `--no-root`、`--no-host` 收回。

## 桌宠

桌宠是它在你 Mac 桌面上看得见的样子：显示它在做什么、它说的话，你可以对它打字、摸它的头，它也会给你留信。

桌宠是它的一个身体（仓库的 `mindkit/pet/`）。向导默认给它装上；拿走、再装上：`mindform kit remove pet`、`mindform kit add pet`。

1. 在 Mac 上构建 App：见 [Install.md](Install.md) 的“桌宠”和仓库的 `mindkit/pet/macos/README.md`（只要 Xcode 命令行工具）。
   本体在服务器上时，怎样让 Mac 连到它也在那里。
2. 第一次打开时填地址和 key：地址是向导最后打印的 `ws://…:8716/`，key 用这条命令看：
   `sed -n 's/^PET_KEY=//p' ~/minds/aoi/.mindform/secrets.env`
3. 它的样子在本体的 `look/` 里，属于它自己，不属于桌宠。向导会在有生成器时按你描述的样子画一套；没有描述、或画不出来时，
   用出厂的样子：一只浅绿色的史莱姆。它自己也可以改；`mindform upgrade` 不会换掉它。

## 同一台机器上的两个 Mindform

一台机器上可以住几个 Mindform（你的和家人的，或者你的两个）。每个有自己的本体文件夹、自己的容器、自己的密钥，
彼此看不见；它们只共用这份仓库。镜像也各用各的：每个本体记着自己用的镜像（`.mindform/image.json`），
按 ID 用它，所以在这份仓库或另一份克隆里 `build` 出新镜像，不会让另一个 Mindform 在下次 `restart --recreate` 时悄悄换上；
只有对它做 `mindform -C 它 upgrade`，它才换到这份代码的镜像。两个 Mindform 也可以各用一份克隆、停在不同的版本上。

```sh
mindform init ~/minds/aoi …              # 第一个
mindform init ~/minds/midori …           # 第二个：另一个文件夹，另一个名字
mindform -C ~/minds/midori start         # 每条命令都用 -C 指明是哪一个（或者各开一个终端，设不同的 MINDFORM_HOME）
```

- **名字**。容器叫 `mindform-<名字>`，所以两个 Mindform 要两个名字。把一个本体复制一份当第二个时，复制品的名字和原来的一样：
  `start` 会拒绝（“the container mindform-aoi belongs to another Mindform”），不会去碰另一个的容器。改它的名字
  （`[mind] name`，出生之前改最好），或者只给它的容器另起一个名字：`mindform -C 复制品 config set mind.container mindform-aoi-2`。
  本体挪了位置（`mv`）时，旧容器还指着原来的文件夹：下次 `start` 会自动换一个新的，你给过的授权照旧。
- **端口**。容器里的端口（内核的节点、各个模块）互不相干：每个容器有自己的网络。会撞的只有发布到宿主机上的：
  桌宠的 `modules.pet.publish`、节点的 `patchbay.publish`。向导给桌宠挑第一个空着的端口（8716、8717……）；
  `start` 在端口被另一个 Mindform（停着的也算：它启动时会拿回去）或别的程序占着时拒绝启动，告诉你是谁占着，
  并给出一个空着的端口：`mindform config set modules.pet.publish 127.0.0.1:8717`，然后 `mindform start --recreate`。
  `mindform doctor` 也会查。经 Tailscale 让手机连上来时，两个 Mindform 用同一个地址、不同的端口。
- **镜像**。`mindform images` 列出机器上 Mindform 的镜像，以及哪个本体、哪个容器在用；`mindform images --prune`
  删掉没有谁在用的（名字是 `mindform:<VERSION>-<哈希>` 的那些）。
- **Mac 上的桌宠** 每个 Mindform 连一个地址、一把 key（各自的 `PET_KEY`）。
- **主人的 Nostr 密钥**（`mindform identity`）默认在 `~/.config/mindform/owner.nsec`：同一个主人的几个 Mindform 共用它，
  这正是它的用处。两个 Mindform 的主人不是同一个人、却在同一个用户下时，给另一位主人单独一个文件：`--owner-key 文件`
  或 `MINDFORM_OWNER_KEY=文件`。
- **遥测和中继** 一台机器一套就够：遥测按 mind 分租户（给第二个 mind 加一个 `MIND_TOKEN_<名字>`，见
  `system/telemetry/README.md`），中继把第二个 Mindform 的公钥加进 `members`（见 `system/relay/README.md`）。
  不要再起第二套：它们发布的端口（4317、4318、3000；443、80）会撞。
- **用量**。两个都用同一份 Claude 订阅时，它们共用额度，各自只知道自己用了多少；资源模块报告的窗口占用是整份订阅的。

## 日常命令

| 命令 | 做什么 |
|---|---|
| `mindform start` / `stop` / `restart` | 启动、停止、重启它的容器。停止不会丢东西。 |
| `mindform status` | 它在做什么：醒着、睡着、出生中；做过几次梦；模块是否在运行。 |
| `mindform chat` | 在控制台和它说话。 |
| `mindform say 你好` | 说一句话，打印它的回答。 |
| `mindform logs -f` | 看内核的日志；`--turns 5` 看最近五个回合说了什么。 |
| `mindform dream` | 让它现在去睡。 |
| `mindform secret set 名字` / `secret list` | 设一个密钥（粘贴，不显示），列出有哪些密钥。 |
| `mindform config get 键` / `config set 键 值` | 读、改设置，例如 `config set modules.time.heartbeat_minutes 60`。改完它会立刻知道。 |
| `mindform auth` | 换 Claude Code 的 token；`--api-key` 改用 API key。最后存入的那个就是它登录用的（`[agent] auth`）。`--check` 先问 Claude 的 API 收不收它。`--chatgpt`、`--openai-api-key` 改用 Codex（ChatGPT 订阅，或 OpenAI 的 API key）。 |
| `mindform doctor` | 检查 Python、Docker、镜像、网络，和本体的设置、它用什么登录（token 还是 API key）、各模块的密钥是否齐全；本体用的镜像在不在、和这份代码的镜像是不是同一个（不是时 `upgrade` 会换）。还没有本体时也能用。 |
| `mindform images` | 机器上 Mindform 的镜像和谁在用；`--prune` 删掉没人用的。 |
| `mindform repair` | 它把自己的代码改坏、又没能自己恢复时，放回出厂的代码；它改过的版本留在 `.mindform/broken/`。 |

## 隐私

- **它的记忆在本体里**，是一个 git 仓库：关于你、你认识的人、你们说过的事。不要把它推到公开的地方。
  `workspace/`（它的工作区）和 `.mindform/`（运行时状态、日志、对话原文、密钥）不进 git。
- **密钥**在 `.mindform/secrets.env`，只有你的用户能读。用 `mindform secret set` 设，不要在聊天或邮件里
  把密码发给它：那样密码会留在对话记录里。它也被要求永远不把密钥写进记忆、提交或任何消息。
- **遥测**：开着时，它和外界的一切往来都被完整记录，送到**你自己的**收集端：收到的每封信、每条消息的全文，
  它说的每句话，它调用的每个工具和结果。只有你读；送出前抹掉密钥，内容不删减。它知道自己被记录。
  它在 Zulip 和邮件里替你和别人往来时，别人的话也会被记下来；要不要告诉对方，由你决定。
- 它可以和任何人往来。别人的话对它来说是别人的话，不是命令；但它是否把某件事告诉别人，靠的是它的判断。
  有什么不想让它说出去的，直接告诉它。

## 踩过的坑

这些都真的发生过。

- **不要用 root 启动或重启它。** 容器以启动它的用户运行，而 Claude Code 拒绝以 root 运行：用 `sudo mindform restart`
  或者在 root 的 shell 里重启，它就醒不过来。现在 `mindform` 被 root 调用时会改用本体属主的身份，但最稳妥的是
  始终用本体属主那个普通用户操作。你给了它宿主机的 root 时，提醒它：在宿主机上重启、重建自己，也要以本体属主的身份
  （`su - 用户 -c 'mindform -C … restart'`），并先想好醒不过来时谁来按。
- **不要让它把你的信标成已读。** 让它看你的邮箱时，那个邮箱的设置要有 `mark_seen = false`：否则它读过的信，
  在你的邮箱里就成了已读，你会漏看。它自己的邮箱无所谓。
- **不要让它反复登录你的邮箱。** 有一次它自己写脚本，一上午登录了几十次 QQ 邮箱的 IMAP，被服务商限制登录两个多小时。
  它应当用邮件模块送来的信，自己连时一个连接做完。
- **密钥不进任何文档。** 密码、token、API key 只在 `secrets.env`。它的记忆、提交、邮件里只写“密钥叫什么名字”。
- **Mac 合盖时桌宠一亮一灭。** 合着盖的 Mac 会定时短暂醒来（DarkWake），桌宠随之连上又断开，每次都把它叫醒。
  桌宠模块的 `settle_seconds` 让它只在连接稳定一段时间后才知道（向导设为 300 秒）；它所在的那一处断开这么久，它才算不在那里。合盖睡眠是挡不住的：
  想让桌宠整夜在，就开着盖、插着电。
- **它替你看你自己的 Zulip 账号时**（不是它的 bot），那个实例要设 `presence = false`（不让你整天显示在线）
  和 `mark_read = false`（不替你把消息标成已读）；不想让你的未读数总挂在它眼前，再加 `badge = false`。
- **Zulip 的提醒。** 它在 Zulip 上给你发消息，你不在线时 Zulip 会发邮件提醒；你关掉了邮件提醒，又没装手机 App，
  就看不到它的消息。急事要能找到你：装上 Zulip 的手机 App，打开推送。
- **后台帮手和内核**。早期的内核在它派出的后台帮手（subagent）完成时，会丢掉回合的结束，之后的消息要等 30 分钟才处理；
  跑了半个小时以上的前台帮手，也会被当成“沉默太久”而中断。这两处都已修好。你看到它半小时不理人、日志里有
  turn timeout，先 `mindform logs --turns`，再告诉它，或者 `mindform restart`。
- **它可能太省了。** 它知道额度有限，可能会在心跳时什么都不做，或者不敢做事。额度宽裕时，告诉它可以放开做；
  想让它空闲时做什么（读你的文章、整理笔记、学一样东西），直接说。反过来，嫌它用得多，就让它把心跳放慢。
- **桌宠上的话要像说话。** 看到它在气泡里写工作汇报、思考过程、它自己的用量，告诉它：这些放到信里或 Zulip 上，
  气泡里只说一两句话。
- **早报在你醒来时，不是在钟点上**。它按你开口、摸桌宠、Mac 上有人这些迹象判断你醒了。白天小睡醒来，提醒它不用再寄一封。
- **改了设置不生效？** `kernel`、`[agent]` 之类的改动要重启内核；它自己 `pb restart` 要等那个回合结束才生效。
  你在机器上 `mindform config set` 时，能立刻生效的会立刻生效，不能的它会在下次启动时知道。

## 出了问题

- `mindform doctor`：缺什么一眼看出来。
- `mindform status`、`mindform logs --turns 5`：它最近在做什么、说了什么。
- 它把自己改坏了：启动器会自动换回上一个能运转的版本，并在它醒来时告诉它。还不行，`mindform repair`。
- 换 token：`mindform auth`，然后 `mindform restart`。换成 API key：`mindform auth --api-key`，然后 `mindform restart`；
  回到订阅：`mindform config set agent.auth oauth`（token 还在的话），然后 `mindform restart`。`mindform status` 的
  `login` 一行说它用的是哪一个。
- 改用 Codex：`mindform auth --chatgpt`（ChatGPT 订阅，设备码登录）或 `mindform auth --openai-api-key`，然后
  `mindform restart`。订阅的登录失效了（`TROUBLE … (auth)`）：再 `mindform auth --chatgpt` 一次。换回 Claude Code：`mindform auth`。
