# Mindform 上手指南

心智体（Mindform）是一套让 LLM agent 持续存在的规范和参考实现。示例里有三个心智体：天野空（主角）、白石结衣、水濑奈奈。她们住在服务器上的一间 3D 工作室里，各自有记忆、日记、伙伴、一台沙箱电脑；你可以打字、说话、给她们看画面，也可以把天野放到桌面上当桌宠。

这是基于 角色许可的非官方同人作品，非商业用途。声音是 Azure 的通用声线，不是藤田咲的克隆。

## 1. 在服务器上启动

在服务器上（example-host）打开你平时用的终端（它会通过 `~/.bashrc` 加载 API key），然后：

```bash
cd /data/Mindform
./scripts/up.sh
```

第一次运行时，脚本会：

1. 让三个心智体出生（生成本体和身份密钥）；
2. 构建沙箱镜像；
3. 构建网页；
4. 启动 relay、三个心智体和 3D 工作室。

这个终端本身就是你和天野的聊天窗口，直接打字即可。按 Ctrl-C 停止；停止时，心智体手上还没处理的感知会保存下来，下次启动继续处理。

模型配置：

| 命令 | 对话 | 后台（心跳、伙伴消息） | 花费 |
|---|---|---|---|
| `./scripts/up.sh`（demo） | Claude Sonnet 5.5（不开 fast mode） | Claude Haiku 5.5 | 三人常驻一天约 $0.5；每次对话约 $0.01–0.03 |
| `./scripts/up.sh --profile dev` | DeepSeek V4.1 Flash | DeepSeek | 几乎不花钱 |
| `./scripts/up.sh --profile test` | 离线替身（只会复读） | 同左 | 免费 |

所有真实花费都记在账本里，总上限 $50，到了就自动停止真实调用。`uv run mindform cost` 可以查看。

## 2. 在 Mac 上看工作室

```bash
ssh -N -L 8770:localhost:8770 example-host
```

保持这个连接，然后在浏览器打开 http://localhost:8770/ 。

为什么用端口转发：浏览器只在 `localhost` 或 HTTPS 下才允许网页使用麦克风和摄像头。服务器默认只监听本机，不对外暴露。用手机或者不想开 ssh 时，见下面的 2b 节（Tailscale + HTTPS）。

页面上可以：

- **打字**：在输入框里说话，房间里的人都听得到。点了谁的名字（天野、小空、小铃、奈奈……）谁就会被唤醒；不点名默认由天野回答，其他人只是旁听。
- **说话**：按住麦克风按钮说话，或者打开免提。识别出来的话会合并成一句发给她们。
- **听**：打开声音开关后，她们会用自己的声线说话，口型跟着声音动。
- **让她看看**：发一帧摄像头画面或屏幕截图给天野。
- **持续观察**：打开后大约每 30 秒给天野一帧画面。她不会因此被唤醒，只会在下次醒来时看到最新的一帧。关掉页面就自动停止。

右下角是 PCL 署名和非官方声明。

## 2b. 在手机上看（Tailscale）

手机和服务器都在你的 tailnet 里，就可以直接访问，不用 ssh。浏览器只在 HTTPS 下才允许网页用麦克风和摄像头，所以用 Tailscale 自带的 HTTPS 代理 `tailscale serve`。它只在你的 tailnet 内可见，不是 Funnel，不对公网开放。

一次性设置：

1. 在 Tailscale 管理后台（login.tailscale.com → DNS）打开 **MagicDNS** 和 **HTTPS Certificates**。
2. 在服务器上执行一次（需要 sudo，这一步要你自己来）：

   ```bash
   sudo tailscale serve --bg 8770
   ```

   - 之后 `https://<机器名>.<你的 tailnet>.ts.net/` 就会转发到本机的 8770 端口。
   - `tailscale serve status` 可以查看，`sudo tailscale serve reset` 撤销。

以后每次启动：

```bash
./scripts/up.sh --tailscale
```

- 启动信息里会打印一条手机链接：`https://<机器名>.<tailnet>.ts.net/?token=…`。
- 第一次用手机打开这条链接后，令牌会存成 cookie，之后直接打开 `https://<机器名>.<tailnet>.ts.net/` 就行。
- 令牌保存在 `var/world_token`，重启不变。想作废就删掉这个文件，下次启动会生成新的。
- 通过这个地址访问必须带令牌；从本机或 ssh 隧道访问 `localhost:8770` 不需要。

手机上：

- 单指拖动转视角，双指缩放；顶部切换工作室和庭院。
- 按住麦克风说话，“让她看看”可以用手机摄像头。
- 声音开关要手动点一下，手机浏览器要求用户手势才能播放声音。
- 手机上默认是省电画质，想要满画质就在地址后面加 `&quality=high`（`?quality=low` 强制省电画质）。
- `pet.html?agent=sora` 是单个角色的简洁页面，也可以在手机上用。

没有开 HTTPS 也能凑合：

- 用 `./scripts/up.sh --host <服务器的 tailscale IP>`，然后打开 `http://<IP>:8770/?token=…`。
- 能看、能打字、能听，但浏览器不允许用麦克风和摄像头。

## 3. 桌面宠物（在 Mac 上运行）

```bash
brew install node                      # 没有 Node 的话（需要 20 以上）
git clone https://github.com/Intercordial/Mindform.git && cd Mindform/pet
npm install
npm start                              # 需要保持上面的 ssh -L 端口转发；第一次会下载约 100 MB 的 Electron
MINDFORM_AGENT=yui npm start           # 换成铃（或 nana）
```

- 桌宠是一个透明、置顶、可以拖动的小窗口。它和网页是同一个天野、同一个事件流，所以状态一致：睡着、思考、说话、工作。
- 可以按住说话，可以让她看看；共享屏幕时每次都由你选择共享哪个屏幕或窗口，不会悄悄共享整个桌面。
- 网页和桌宠同时打开声音的话会听到两遍，只在一处打开就好。
- 详细说明见 `pet/README.md`，用 `MINDFORM_URL` 可以连别的地址。

## 4. 放入角色模型

现在用的是 pixiv 官方的示例模型，按发色区分三人。要换成选定的 gasl 模型，需要登录 pixiv 后从 VRoid Hub 手动下载（模型不允许再分发，所以不进仓库）：

| 角色 | 链接 | 保存为 |
|---|---|---|
| 天野空 ver4.5 | https://hub.vroid.com/ | `sora.vrm` |
| 白石结衣 ver2.5 | https://hub.vroid.com/ | `yui.vrm` |
| 水濑奈奈 ver2.8 | https://hub.vroid.com/ | `nana.vrm` |

```bash
scp ~/Downloads/<天野>.vrm example-host:/data/Mindform/assets/models/sora.vrm   # 另外两个同理
```

放好后刷新页面就会生效，不用重启。

## 5. 和她们相处

- 她们平时靠心跳（每 10 分钟）醒来：写日记、整理记忆、给自己定闹钟。没事就继续休息，不会骚扰你。
- 你说过的重要事情（名字、喜好、约定），她们会当场记进笔记。重启后也记得。
- 伙伴之间用签名加密的消息联系。陌生人的消息不会唤醒她们，伪造的消息会被隔离。
- 天野有一台断网的沙箱电脑，可以帮你写脚本、跑程序。危险命令要她二次确认，执行前会拍快照，可以撤销。只有你在场时才会执行；别人发来的消息不能让她动电脑。

## 6. 春庭、乐器、书架和项目板

- **两个区域**：工作室，以及拉门外的春庭（枝垂樱、池塘、回廊、常夜灯石柱）。页面上可以切换视角。春庭里的樱花一直开着，昼夜跟随真实时间。
  - 她们可以走到任何地方。说话和演奏只有同一区域的伙伴听得到，你在任何区域都听得到、看得到。
- **用东西**：比如点亮或熄灭石灯笼，给锦鲤喂食。暮色降临时，可能会有人记得去点灯。
- **乐器**：工作室有键盘，春庭有筝。她们用一种简单的记谱法作曲和演奏。
  - 记谱法写在书架上的《作曲小手册》里。
  - 打开声音开关后，网页会用合成音色演奏出来。
- **书架**：809 部公有领域的作品。
  - 内容：唐诗三百首、宋词三百首、诗经选、小仓百人一首、芭蕉俳句，以及原创的《作曲小手册》《庭院手记》《写歌词的小笔记》。
  - 她们会读，会记书签，也会拿来写歌词。
- **项目板**：三人共享，例如合作项目《春庭之歌》（奈奈写词、天野作曲、铃编曲）。
  - 板子存在 `var/shared/board.json`，你也可以直接看。
- **自己的目标**：每个人有 `self/goals.md`。心跳时，精力好就推进一小步自己的事；夜里（23 点到 7 点）只休息。
- **小事件**：每隔 15 到 40 分钟，庭院或工作室里会发生一件小事（风吹落花瓣、锦鲤跃出水面、窗外下雨……）。她们下次醒来时会注意到。
- **你回来时**：离开 20 分钟以上再打开页面，天野会被叫醒，可能会跟你打招呼。夜里不会叫醒。
- **语气**：她们说话时可以选语气（开心、温柔、难过、兴奋、害羞……），会映射到 Azure 的情感风格。没有对应风格的声线（例如铃的 Xiaomeng）就用语速和音高来表现。
- **持续观察**：开着时，你每次打字或说话都会先补发一帧最新画面。

## 7. 热插拔和让她们改造自己

- **热插拔（你来改）**：在 `var/minds/<名字>/mind.toml` 的 `[envs] enabled` 里增删环境，存盘即可，不用重启。
  - 新的组合会先检查，在她下一次醒来时生效，她会收到一条“环境 X 已接入或移除”的说明。
  - 检查不通过时，保持原样，原因写在日志里。
  - `llm.params` 等参数也会在下次醒来时生效；换模型后端需要重启。
- **让她自己改（design 环境）**：
  - 她能改的只有这些：从你允许的 `[envs] available` 里加环境、去掉非核心环境、调有上下界的参数（例如心跳间隔 300 到 3600 秒）、换动作编码方式、改组织器。
  - 流程：先提议，系统做类型检查和干跑，报告上下文大小、工具数和缓存影响；她提交后，从下一次醒来时生效。
  - 每个版本都存在 `ontology/genome/`，可以随时回滚。应用失败会自动回滚。
  - time、user、self、design 是核心，去不掉，所以“改造自己的能力”始终保留。
  - 只有你在场、或者她自己主动的时候才能提交；伙伴的消息不能让她改造自己。
- **动作编码**：`mind.toml` 的 `[llm] tools = "meta"` 换成 deep embedding 编码，也就是只给模型一个 `call` 工具，动作写成 `env.action(...)` 代码，由我们解析并做类型检查。默认是 `native`（每个动作一个原生工具）。
  - 实测（Sonnet，10 个任务）：两种都 10/10 完成；meta 便宜约 18%，快约 20%。

## 8. Claude Code 外包（用你的订阅）

- 天野可以把较重的活交给服务器上的 Claude Code：写程序、查资料、写长稿。走你的 Claude Code 订阅，不占 API 预算。
  - 它在 `var/minds/sora/claude_code/` 里工作，只能读写这个目录里的文件，不能执行命令。
  - 它不会加载你的设置、hooks 和 MCP 服务器，也拿不到任何 API key。
  - 做完后结果会叫醒天野，她再转告你。
- 限制：
  - 同时只能做一件，每小时最多 6 件，单件最长 15 分钟；
  - 只有你在场或她主动时才能派活，伙伴的消息不能动用你的订阅；
  - 结果当作外部文本处理，不能直接触发特权操作（再派活、改造自己、动电脑）。
- 配置在 `mind.toml` 的 `[claude_code]` 里：`model`、`per_hour`、`timeout_s`、`web`。想关掉，就从 `enabled` 里去掉 `claude_code`。

## 9. 看她们的“内心”

```bash
uv run mindform episodes sora            # 每次醒来感知到了什么、想了什么、做了什么
uv run mindform prompt-dump sora --full  # 最近一次请求的完整上下文、缓存断点和工具列表
uv run mindform cost                     # 花费
uv run mindform modules sora             # 装了哪些模块、谁依赖谁、设计版本、上下文段的变动统计
uv run mindform modules sora --html /tmp/sora-modules.html   # 同样的内容，生成一个可以点开的网页（依赖图）
```

`modules` 读的是 `var/minds/<名字>/state/modules.json`：心智体启动时、模块变化后、每次醒来后都会更新。没有这个文件时，先运行一次这个心智体。

她们的文件都在 `var/minds/<名字>/ontology/`：

- `self/soul.md`：人格
- `self/charter.md`：纲领
- `memory/notes/`：记忆笔记
- `memory/episodic/`：日记
- `organizer.toml`：上下文组织器，也就是她们自己的“DNA”，她们可以自己改。
  - 模块可以提供自己的上下文段，写法是 `module:<模块>/<段>`。`mindform modules` 会列出每个模块提供的段。
  - 例如项目板提供 `module:board/open`（进行中的事项，只列标题）。默认不启用；想让她一直看到项目板，就在 `organizer.toml` 里加一段（放在 semi 层，或者更靠后的 dynamic 层；放进 stable 层会被跳过，并提示她）：

    ```toml
    [[segments]]
    key = "board"
    tier = "semi"
    source = "module:board/open"
    title = "Open items on the project board"
    ```

每次 LLM 请求都完整记录在 `runs/<名字>/llm.jsonl`（密钥已脱敏）。

## 10. 常见问题

- **没有声音或麦克风**：确认是通过 `localhost` 打开的页面；确认服务器的 shell 里有 `AZURE_SPEECH_KEY` 和 `AZURE_SPEECH_REGION`；还要在页面上点一下声音开关（浏览器要求用户手势才允许播放）。
- **端口被占用**：`./scripts/up.sh --world-port 8771 --relay-port 8781`，转发的端口要跟着改。
- **想让某个心智体重新出生**：先停掉 `up.sh`，执行 `rm -rf var/minds/sora`，再启动 `up.sh`。旧的记忆会全部丢失。
- **改声线或时区**：编辑 `var/minds/<名字>/mind.toml` 里的 `[voice]` 和 `timezone`。时区默认取服务器的，如果你在别的时区，记得改，否则她们会按服务器时间判断“现在是晚上”。

## 11. 代码和规范在哪

- 规范：`spec/`，每条规范都有一致性测试。
- 设计：`docs/design/`。
- 决策记录：`docs/DECISIONS.md`。
- 每个里程碑的报告：`docs/reports/`。

开发相关的说明在 `AGENTS.md`。
