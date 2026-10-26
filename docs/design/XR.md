# XR：用 Vision Pro 走进世界（实验分支 `xr`）

状态：探索轮（XR-1），在 worktree 分支 `xr` 上进行，不进 main 的 M7（Xirang）主线。
来源：`PRIVATE/XRSupport.md`（用户与 agent 的讨论，第 6、7、9 节），以及本轮的代码阅读和平台调研（2026-10-26）。

## 1. 目标与范围

在现有网页世界视图上加 WebXR 沉浸模式，Vision Pro 优先（visionOS Safari，immersive-vr），同一个页面也能在 Quest、PC VR 上用。本轮交付：

1. **XR 基础**：进入和退出沉浸、1:1 尺度、出生点、传送、天空、反射修正、XR 画质档。
2. **交互**：目光加捏合（Vision Pro）和手柄统一成"指向 / 选择"。捏地面是传送，捏角色是"对她说"（按住说话），捏物体是"指着这个"。
3. **世界内界面**：角色头顶的名字和气泡（3D），一块随身的"笔记本"面板（对话记录、字幕、连接、开关）。
4. **空间音频**：角色的声音从她所在的位置传来，有距离衰减；乐器和环境音也一样。
5. **主人在场（presence）**：客户端把头部位姿和朝向整理成语义信号；服务器新增 `presence` 环境模块，把它变成心智体的感知；点名规则扩展为"名字 > 捏合对象 > 朝向 > 同区域最近的一位 > 主持"。
6. **开发遥测**：`?debug=1` 把会话特性、输入源、帧时间、报错发回服务器，写到 `runs/xr/`；构建更新后可以从面板刷新。
7. **自动化测试**：Python 单元和一致性测试覆盖服务器侧；IWER + Playwright 在无头 Chromium 里跑一遍沉浸流程。

不做：AR 透视（visionOS 网页不支持）、WebGPU 渲染器、主人直接使用物体（本轮只"指"）、主人的化身被其他观看者看到、可扩展世界。

## 2. 平台事实（调研结论，均有来源，见第 10 节）

| 事实 | 对设计的影响 |
|---|---|
| visionOS Safari 自 visionOS 2 起默认支持 immersive-vr；immersive-ar 在 visionOS 27 仍不支持 | 只做 immersive-vr |
| 参考空间只有 `local-floor`（加 viewer / local） | 用 `local-floor`，传送靠玩家 rig 移动 |
| **网页拿不到连续的眼动目光**。输入是 `transient-pointer`：捏合时出现，射线起点在双眼、方向是捏合那一刻的目光，之后跟着手移动；松开后消失。没有悬停 | "看着谁说话"改用**头部朝向**（锥形加停留）；"看着谁捏合"能精确知道目光所指 |
| 手部追踪要 `hand-tracking` 可选特性，会多一次授权弹窗，而且开了以后系统不再显示真手，页面要自己画手；模拟器没有手 | 手部追踪默认关闭，`?hands=1` 才请求（挥手检测是实验功能） |
| 无法设定帧率（没有 `updateTargetFrameRate`），实际帧率要测；`framebufferScaleFactor` 只能小于 1；`setFoveation` 无效（系统自动注视点渲染） | 画质靠 scale < 1、关反射、减阴影；遥测测帧率 |
| 沉浸时页面 DOM 不可见，没有键盘 | 所有界面都要在场景里；XR 中只能语音输入 |
| 进入需要用户手势，每次都有系统确认；需要 HTTPS（`tailscale serve` 满足） | 自己写"进入 VR"按钮；在点击里先启用音频、预热麦克风 |
| visionOS 上 WebXR 开始时 Web Audio 可能被挂起（three#27779） | `statechange` 自动 resume；进入时 resume |
| Line2 在 Vision Pro 上画成满屏 | 射线和传送标记只用普通 Line / 网格 |
| IWER 不会生成 transient-pointer，但可以把手的输入源改成 transient-pointer 模拟一次捏合 | 测试用这个垫片；真实的目光加捏合要真机验证 |

## 3. 交互模型

统一的指针事件（`web/src/xr/input.ts`）：每个 XR 输入源的 `selectstart` / `selectend` 都变成 `start` / `end` 事件，附带世界坐标的射线和命中结果（`pick.ts`）。Vision Pro 上 `start` 的射线就是目光所指；Quest 手柄的射线来自手柄，并且有悬停。

| 捏合（或扳机）落在 | 轻点（< 0.3 s） | 按住 |
|---|---|---|
| 面板按钮 | 按下按钮 | 同轻点 |
| 角色 | 指着她（`point`，不唤醒） | **按住说话，对象就是她**（`voice` 带 `to`、`by: 'pinch'`），松开结束 |
| 物体（灯笼、池塘、键盘……） | 指着它（`point`，下一句话带上指代） | 同轻点 |
| 可走的地面 | 传送到那里 | 显示落点，松开时按当前射线传送（Vision Pro 上射线跟手移动，可以微调） |
| 其他 | 无 | 无 |

- 有手柄摇杆时支持 30° 分段转向；Vision Pro 上直接转身。
- 出生点：当前区域的视角（`stage.views[area]`）方向，离焦点约 2.6 m，面朝焦点，吸附到可走的格子上。
- 楼层高度：rig 的 y 平滑跟随头部下方的 `stage.floorY`，从檐廊走到庭院时会自然下降。
- 角色反应（纯客户端，不花 token）：主人朝向某个角色超过约 1 s、距离在 4 m 内时，她会回看主人一会儿；主人说话时，同区域的角色看向主人（已有 `glanceAll`）。

## 4. 客户端结构（`web/src/xr/`）

| 文件 | 职责 |
|---|---|
| `types.ts` | 共享接口：`XRContext`、`XRModule`、`PlayerRig`、`Ray`、`PickHit`、`XRPointerEvent`、`XRSurface`、`PresenceApi`、`XRFeed` |
| `index.ts` | `XRMode`：会话生命周期、模块编排、每帧更新、和 `main.ts` 的衔接 |
| `session.ts` | 支持检测、"进入 VR"按钮、`requestSession`、framebuffer scale、进入前的预热（音频、麦克风） |
| `rig.ts` | 玩家 rig（`THREE.Group`，相机和输入源都挂在里面）：出生点、传送、楼层跟随、分段转向、头部位姿 |
| `input.ts` | 输入源 0..3、指针事件、按住时长、手柄悬停射线 |
| `pick.ts` | 命中检测：面板 → 角色（头部和身体胶囊体）→ 物体（解析形状）→ 地面（高度场步进 + `nav.isFree`） |
| `interact.ts` | 上表的状态机：传送标记、高亮、调用 `PresenceApi` |
| `sky.ts` | XR 专用天空（渐变 + 夜晚星星，跟随日照） |
| `labels.ts` | 3D 名字牌和气泡（CanvasTexture），数据来自 `AvatarOverlay` 的钩子 |
| `panel.ts` | 随身面板：最近对话、字幕、连接状态、音频 / 免提 / 回正 / 退出 / 调试按钮 |
| `audio.ts` | 空间音频：相机上的 `AudioListener`，每个角色头部一个 `PositionalAudio` 作为语音的出口 |
| `presence.ts` | 朝向追踪（锥形、停留、迟滞）、`presence` 消息、`point` / `gesture`、给 `voice` 盖 `to` |
| `telemetry.ts` | `?debug=1`：控制台和报错捕获、会话信息、帧统计、`reload` |
| `hands.ts` | `?hands=1`：画简单的手、挥手检测（实验） |

`main.ts` 的改动：`renderer.xr.enabled = true`，循环改为 `renderer.setAnimationLoop`；沉浸时跳过 OrbitControls、CameraRig、DOM 覆盖层和窗口 resize；会话结束时恢复相机视角。

现有文件的配合：`water.ts`（反射在 XR 中关掉 `xr.enabled` 再渲染、按眼睛视口定尺寸、`REFLECT_LAYER` 改到 4）、`stage.ts`（可拾取形状、环境音位置）、`nav.ts`（公开 `nearestFree`）、`quality.ts`（XR 档、帧预算阈值随帧率）、`overlay.ts`（给 3D 标签的钩子）、`speech-player.ts` / `instruments.ts`（音频出口可替换）、`media-controls.ts` / `voice-input.ts`（公开启用音频、按住说话的接口、`to` 提供者、XR 中保持麦克风流）、`protocol.ts`（新消息和校验）、`world-view.ts`（角色回看主人）。

## 5. 协议（`docs/design/world-protocol.md` 同步更新）

客户端 → 服务器（新增；旧服务器会忽略未知类型）：

```
presence  {type:"presence", xr:true, area, pos:[x,y,z], yaw, facing}   头部位置（米，世界坐标），朝向角 yaw=atan2(fx,fz)，facing=正对的角色 id 或 null
presence  {type:"presence", xr:false}                                   离开沉浸
point     {type:"point", target}                                        捏合指向的物体 id 或角色 id
gesture   {type:"gesture", kind:"wave", to}                             挥手（只在开了手部追踪时）
voice     {..., to?, by?: "pinch"|"facing"}                             这句话的对象和依据
xr_debug  {type:"xr_debug", event, data}                                遥测（只在 ?debug=1）
```

- `presence` 在变化时发送（移动超过 0.25 m、转向超过 15°、facing 或区域变化），最多 4 次每秒，沉浸期间每 5 s 保活一次；重连后重发。
- 服务器→客户端：`heard` 增加 `to`（被点名的角色 id 列表）；新增 `reload`（只发给发过 `xr_debug hello` 的连接，`web/dist/index.html` 更新时）。

服务器端的校验：所有数值必须是有限数且有界，id 必须存在；格式不对就丢弃，不能断开连接。每个连接有令牌桶限速。只有一个沉浸中的连接拥有"主人的身体"，它断开或发 `xr:false` 时身体消失。

## 6. 服务器：主人在场

- `src/mindform/presence.py`（纯逻辑，时间作为参数传入）：`OwnerBody`、`PresenceTracker`（区域、附近、注视停留、手势冷却，带迟滞）、`choose_addressees`（点名规则）。
- `src/mindform/env/presence.py`：`PresenceEnv(world, agent_id)`，仿照 `VoiceEnv`。需要 `world` 接口。

| 流 | 唤醒 | 溢出 | 例子 |
|---|---|---|---|
| `presence.near` | 否 | `latest` | "Yingte stepped into the world in person (VR headset), in the spring garden by the pond." / "Yingte came up close to you." |
| `presence.attention` | 否 | `latest` | "Yingte has been looking at you for a few seconds." 只给被看的那一位；停留 ≥ 2 s；每位最多 30 s 一次 |
| `presence.gesture` | 是，交互 | `keep_all:5` | "Yingte waved at you." 每位最多 20 s 一次 |

- 指代不单独成流：10 s 内最近一次 `point` 作为附注跟着下一句话进入感知（`note_for_mind`），并且留在历史里。
- `observe()`：主人有身体时报告"在哪个区域、哪个位置附近、离你多远、正对着谁"。
- **点名规则（R-3）**：
  1. `by:"pinch"` 且对象有效：对象 ∪ 名字里点到的；
  2. 否则名字里点到的；
  3. 否则 `by:"facing"` 的对象；
  4. 否则主人有身体时，同区域离主人最近的一位；
  5. 否则主持。
  
  被这样选中的心智体会收到原因说明（"他看着你捏合着说的"等）。W-6 不变：主人说的话所有心智体都能听到，没被点名的是旁听。
- 遥测：`xr_debug` 写到 `runs/xr/<日期>.jsonl`，按连接限速，单条和单文件都有上限，经过日志脱敏，永远不进入心智体。

规范：新增 `spec/presence.md`（R-1..R-7），修订 W-2 和 V-1 引用 R-3。

## 7. 画质

- XR 档：`framebufferScaleFactor` 默认 0.85（`?xrscale=` 可调，范围 0.5–1.0），阴影 1024，池塘反射默认关（只反射天空），花瓣和萤火虫减量。`?quality=high` 时反射打开（两只眼睛各渲染一次）。
- 帧预算：阈值是测得的 XR 帧间隔的 1.3 倍；太慢时降运行时画质（scale 不能在会话中改）。
- 遥测记录实际帧率、draw call、三角形数、帧缓冲尺寸，第一次上真机就能知道瓶颈。

## 8. 测试

- `tests/test_presence.py`：追踪器（显式时间）、流定义、无坐标的文本、WebSocket 往返（身体归属、坏数据不断开）、点名规则、指代附注进入历史、手势限速、热插拔、指令的确定性。
- `tests/test_xr_browser.py`（标记 `browser`）：
  - 启动进程内 World（服务 `web/dist`，模型来自 `assets/models`），三个心智体各有 world、voice、presence 三个模块，感知收进列表。
  - 用 node 跑 `web/e2e/xr.mjs`（`--base <url> --out <dir>`，最后输出一行 JSON）。脚本在无头 Chromium 里用 IWER 模拟一台类 Vision Pro 的设备：只有 immersive-vr、local-floor 和手部追踪，没有手柄。捏合的模拟办法是把右手的输入源临时改成 `transient-pointer`，从双眼位置沿目光方向发出射线。
  - 断言：
    - 点按钮进入沉浸；`setAnimationLoop` 里收到 XRFrame；眼高 1.6 m；双眼都有画面。
    - 捏地面传送到可走的格子，按住时显示落点圈；在春庭里也传送一次。
    - 捏灯笼发出 `point`，服务器收到。
    - 朝向 Sora 3 秒后用免提说一句：只有 Sora 的 voice 流收到，附注写明“正对着她”；另外两位只是旁听；Sora 收到 `presence.attention`。
    - presence 消息到达，服务器上有身体；用面板的“退出 VR”离开后发出 `xr:false`，身体消失。
    - 遥测写入 `MINDFORM_RUNS/xr/*.jsonl`，有 hello、session、frames、session_end，不含访问令牌。
    - 页面没有报错。预期内的噪声（CDN、模型 404）单独列出，不算失败。
  - 截图保存到 `runs/xr/shots/`（可用 `MINDFORM_XR_SHOTS` 改位置），文件名是 `<名字>.png`（左眼）和 `<名字>-stereo.png`（双眼）：
    - `xr-spawn`：工作室出生点、面板、名字牌；
    - `xr-teleport-ring`：落点圈；
    - `xr-bubble`：对话气泡；
    - `xr-garden`：传送到春庭后的天空、樱花、池塘；
    - `2d-before`、`2d-after`：进入前和退出后的普通页面。
  - 缺 node、`web/dist`、`web/node_modules` 里的 playwright-core 或 IWER、playwright 缓存里对应版本的 Chromium、或者 `assets/models` 里没有 VRM 时跳过。
  - SwiftShader 每秒只能画两三帧，一次大约两分钟。
- IWER（2.6.0）和 playwright-core（1.64.1，对应缓存的 chromium-1248）是 `web/package.json` 里锁定版本的 devDependencies，只在测试脚本里通过 init script 注入，不进构建产物。

## 9. 决定（默认值，可改）

| 问题 | 选择 | 理由 | 怎么改 |
|---|---|---|---|
| "看着谁说话"用什么信号 | 头部朝向（20° 锥形、停留 0.4 s 进入、28° / 0.6 s 退出）；捏合对象优先 | 网页没有眼动目光 | `presence.ts` 常量 |
| 主人有身体后，说话是否只让同区域听到 | 不改 W-6：所有心智体都听得到 | 改动最小；距离只影响空间音频 | 规范 W-6 加条件 |
| 挥手是否唤醒 | 唤醒，每位 20 s 一次；只在 `?hands=1` 时有 | 打招呼本来就该有回应；手部追踪成本高，默认关 | `PresenceEnv` 流定义 |
| 不同区域的角色声音 | 距离衰减（参考 1.5 m，最大 14 m，线性），另一区域再乘 0.35 | 隔着门也能隐约听到，字幕面板有全文 | `audio.ts` 常量 |
| 主人能否直接用物体 | 本轮不能，只能指 | 需要新的服务器动作和规范 | 之后加 `owner_use` |
| 传送还是平滑移动 | 只传送（加摇杆分段转向） | 防晕动；Vision Pro 没有摇杆 | — |
| 模块名 | `presence`（流 `presence.*`），和已有的 `world.presence` 流区分 | 用户的命名 | — |

## 10. 真机检查清单（需要你戴上 Vision Pro）

1. 服务器上 `tailscale serve` 指向世界端口（GUIDE 2b、2c），Vision Pro 打开 `https://<机器名>.<tailnet>.ts.net/?token=…&debug=1`（只需带一次 token）。
2. 点"进入 VR"，确认系统弹窗。检查：天空、1:1 尺度、出生位置、能否看清名字牌和面板。
3. 看着地面捏合：传送；看着 Sora 捏住不放说话：她回答；看着灯笼捏一下再说"把这盏点亮"。
4. 打开面板的调试页，读实际帧率；`runs/xr/` 里会有完整记录，告诉我文件名即可。
5. 如果声音没有了：在面板上点"声音"重新开启，并记下当时的情况。

## 参考来源

- WebKit, Introducing natural input for WebXR in Apple Vision Pro: https://webkit.org/blog/15162/introducing-natural-input-for-webxr-in-apple-vision-pro/
- WWDC24 10066 Build immersive web experiences with WebXR: https://developer.apple.com/videos/play/wwdc2024/10066/
- WWDC24 10065 Optimize for the spatial web: https://developer.apple.com/videos/play/wwdc2024/10065/
- Safari 18 / 18.2 / 26.2 / 27 release notes: https://developer.apple.com/documentation/safari-release-notes
- aframe#5599（visionOS 只支持 local-floor）: https://github.com/aframevr/aframe/issues/5599
- three.js #27698（没有悬停）、#27779（音频挂起）、#27968（scale > 1 无效）、#30347（Line2）
- WebKit 源码：WebXRWebGLLayer.idl（fixedFoveation FIXME）、WKXRTrackingManager.mm（transient pointer）、PlatformXRCompositor.mm
- IWER: https://github.com/meta-quest/immersive-web-emulation-runtime
- Inspecting visionOS: https://developer.apple.com/documentation/safari-developer-tools/inspecting-visionos
