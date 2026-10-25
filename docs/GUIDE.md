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

为什么用端口转发：浏览器只在 `localhost` 或 HTTPS 下才允许网页使用麦克风和摄像头。服务器默认只监听本机，不对外暴露；也不建议直接用 tailscale 访问 `http://example-host:8770`，那样语音和视觉用不了。

页面上可以：

- **打字**：在输入框里说话，房间里的人都听得到。点了谁的名字（天野、小空、小铃、奈奈……）谁就会被唤醒；不点名默认由天野回答，其他人只是旁听。
- **说话**：按住麦克风按钮说话，或者打开免提。识别出来的话会合并成一句发给她们。
- **听**：打开声音开关后，她们会用自己的声线说话，口型跟着声音动。
- **让她看看**：发一帧摄像头画面或屏幕截图给天野。
- **持续观察**：打开后大约每 30 秒给天野一帧画面。她不会因此被唤醒，只会在下次醒来时看到最新的一帧。关掉页面就自动停止。

右下角是 PCL 署名和非官方声明。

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

## 6. 看她们的“内心”

```bash
uv run mindform episodes sora            # 每次醒来感知到了什么、想了什么、做了什么
uv run mindform prompt-dump sora --full  # 最近一次请求的完整上下文、缓存断点和工具列表
uv run mindform cost                     # 花费
```

她们的文件都在 `var/minds/<名字>/ontology/`：

- `self/soul.md`：人格
- `self/charter.md`：纲领
- `memory/notes/`：记忆笔记
- `memory/episodic/`：日记
- `organizer.toml`：上下文组织器，也就是她们自己的“DNA”，她们可以自己改。

每次 LLM 请求都完整记录在 `runs/<名字>/llm.jsonl`（密钥已脱敏）。

## 7. 常见问题

- **没有声音或麦克风**：确认是通过 `localhost` 打开的页面；确认服务器的 shell 里有 `AZURE_SPEECH_KEY` 和 `AZURE_SPEECH_REGION`；还要在页面上点一下声音开关（浏览器要求用户手势才允许播放）。
- **端口被占用**：`./scripts/up.sh --world-port 8771 --relay-port 8781`，转发的端口要跟着改。
- **想让某个心智体重新出生**：先停掉 `up.sh`，执行 `rm -rf var/minds/sora`，再启动 `up.sh`。旧的记忆会全部丢失。
- **改声线或时区**：编辑 `var/minds/<名字>/mind.toml` 里的 `[voice]` 和 `timezone`。时区默认取服务器的，如果你在别的时区，记得改，否则她们会按服务器时间判断“现在是晚上”。

## 8. 代码和规范在哪

- 规范：`spec/`，每条规范都有一致性测试。
- 设计：`docs/design/`。
- 决策记录：`docs/DECISIONS.md`。
- 每个里程碑的报告：`docs/reports/`。

开发相关的说明在 `AGENTS.md`。
