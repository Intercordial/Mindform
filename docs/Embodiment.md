# 唯一具身原则与 MindKit

2026-12-01 主人定下。这份文档是设计，也是三个实现分支共同遵守的契约；做完的部分并入 Design.md 和各自的 README。

## 原则

**一个 Mindform 同一时刻只在一个身体里。**

- **身体**（具身模块）：Mindform 被看见、被触碰、在某处行动的地方。桌宠、以后的 Intercordial、手机和手表上的样子、物理机器人。
- **通路**：邮件、Zulip、Gate。它们是信和电话，可以同时有很多条，不受这条原则约束。
- Mindform 知道自己所有的身体，但同时只装载一个。换身体靠热插拔，是轻的：像从一个房间走到另一个房间，不是搬家。
  换的时候要被看见（旧的那边淡出，新的那边出现），也要被记下（Mindform 自己知道刚才走过来了）。
- 一个身体里也可能有几处**位置**（同一个桌宠，mbp 上一处，手机上一处）。原则同样适用：同一时刻只在一处显示。
  Mindform 所在之处 = 身体 + 位置，写作 `pet@mbp`。
- 随身带着的：**形象**（look）和**信件**。走到哪个身体，没读的信就在哪个身体的脚边。
- 谁来换：主人可以从外面换（boot 工具、控制台命令）；Mindform 也可以自己换，而且以自己换为主。
  身体只提供线索（哪一处有人在叫、最近哪里有人碰过），不替 Mindform 决定。
- 理由：具身感（"在"有分量，因为可以"不在"）；不同前端的行为不再互相打架（只有一个前端在说话）；
  将来是机器人时，同一时刻只有一副手在动。

## MindKit

MindKit 是 Mindform 的身体的集合：每个身体是**本体一侧的模块** + **设备一侧的前端**。仓库里：

```
mindkit/
  README.md            什么是身体、怎样写一个新身体、身体的契约（下面"身体的契约"一节）
  pet/
    module/            本体一侧：Patchbay 节点（原 body/modules/pet/，含 skin-src/）
    macos/             设备一侧：macOS 桌宠（Swift；它取代了原 apps/pet/、后来的 mac/ 里的 Tauri 版）
    core/              face 共用的 Swift 包 PetCore
  （以后）phone/ watch/ intercordial/ robot/
```

- 本体模板（`body/`）不再自带 pet。`mindform kit list` 列出 MindKit 里的身体和本体装了哪些；
  `mindform kit add <名字>` 把 `mindkit/<名字>/module/` 装进本体的 `modules/<名字>/`，并写 `[modules.<名字>]`（带 `embodiment = true`）；
  `mindform kit remove <名字>`。向导默认装 pet。
- 装进本体以后它就是一个普通模块（内核和启动器看到的仍是 `modules/<名字>/`）。`mindform upgrade` 知道装进来的身体来自
  `mindkit/<名字>/module/`，按同样的三方合并升级它们。
- 已有的本体：`modules/pet/` 原地不动，`[modules.pet]` 加上 `embodiment = true`；升级时它的来源换成 `mindkit/pet/module/`。
- **形象**属于 Mindform，不属于某个身体：从 `modules/pet/skin/` 挪到本体根目录的 `look/`（skin.json 和图片）。
  `look/` 在 OWN 里，升级和 repair 不碰。身体从 `look/` 读形象（pet 的设置 `skin` 默认改为 `look`）。
  旧本体升级时把 `modules/pet/skin/` 挪到 `look/`（不改内容）。

## 内核

- 设置：一个模块的 `[modules.X]` 里 `embodiment = true`，它就是身体。所在之处存在运行时状态里（`.mindform/state.json` 的 `where`），
  重启后仍在；`[embodiment] start = "pet"` 是没有记录时的默认。
- **同时只运行一个身体模块**。其他身体模块启用着但不启动（`pb modules` 显示 `dormant`）。
- `pb go <身体>[@<位置>]`：换身体（热插拔：停旧的、起新的）或在同一个身体里换位置（给身体的 `go` 端口发一个信号，不重启）。
  新的身体一分钟内没起来，就回到原来的，并告诉 Mindform。`pb go` 不带参数：说出现在在哪、还可以去哪。
- 每个信号前那行环境里多一项：**所在**（`在 pet@mbp`，或 `不在任何身体里`）。没有身体时 Mindform 照样醒着、收信，只是不在任何地方。
- 换完以后，内核给 Mindform 一个 `kernel/embodied` 信号：`{"from": "pet@mbp", "to": "pet@phone", "by": "mind" | "owner" | "fallback"}`。
- `body` 是当前身体的别名：`pb emit body express happy`、`pb emit body letter '{...}'` 发给当前身体，不用知道它叫什么。
  不在任何身体里时，发给 `body` 的信号被拒绝（说明原因）；信件例外，见下。
- **信件归内核**：内核把信存在 `.mindform/letters.json`（最近 100 封），是唯一的记录。`pb emit body letter` 由内核收下，
  交给当前身体；换身体时交给新的身体（全部，带已读状态）。身体报告 `read` 时，内核记下已读，再把 `read` 转给 Mindform。
  不在任何身体里时信照样收下，等有了身体再交出去。
- 说出的话（回合的最后一段）只给当前身体和控制台。

### 实现时的取舍（内核，分支 B）

实现见 Design.md 的“身体”。和上面不同或上面没说的：

- `[embodiment] start` 缺省为空；没有记录、`start` 也不是启用的身体时，进入按名字的第一个身体（只有一个身体的本体不必设它）。
- 没有“离开所有身体”的命令：不在任何身体里只发生在没有启用的身体时。
- `pb go @位置` 是当前身体里换位置的简写。内核把它发给身体，由身体判断有没有这一处（身体的 `places` 要等稳定才报告，
  刚连上、刚叫过的那处它已经有了；2026-12-02 改，之前内核按报告过的位置拒绝，改名后的 MBP 叫了却 5 分钟去不了）。
  身体在 `error` 上回答没有这一处时拒绝；身体在 10 秒内报告 `here` 是它，才算换了、
  才发 `kernel/embodied`，否则回复错误（之后到了由 `places` 告诉 Mindform）。
- 回退时的 `kernel/embodied`：`from` 是没能去成的身体，另带 `error` 和 `log`。`pb reload` 换了身体（所在的身体停用了，或有了第一个身体）
  不发 `kernel/embodied`，写在 reload 的回复和 `kernel/reload` 里；`by` 只有 `mind`、`owner`、`fallback`。
- 重启后“所在之处仍在”包括位置：身体启动后一分钟内，它报告记着的位置可去而不在那里时，内核在 `go` 上发一次。
- 身体的 `places` 作为状态信号（`flush`）交给 Mindform，`call` 照常交给它：都是线索。
- 信：`pb emit body letter` 格式不对时直接报错（不经身体的 `error`）。已读交给 Mindform 时是 `<身体>/read`（身体的节点名），
  不是 `kernel/read`；内核不认识的 `id` 原样转交。按名字发给身体的信（`pb emit pet letter`）也归内核。
  `letters` 不能直接 `pb emit`。按名字发给 `dormant` 的身体时拒绝，提示 `pb go`。
- 兼容 C 之前的 pet：没有 `letters` 输入而有 `letter` 输入的身体，内核把每封新信连同 `id` 发到 `letter`（pet 照旧自己也存一份、
  自己报告 `read`，内核去重）；第一次启动时把 `.mindform/modules/*/letters.json` 接过来，其中打开过而没告诉过 Mindform 的补告诉一次。
- 主人的“控制台命令”没有做：主人用 `mindform go`。

## 身体的契约（每个身体模块都要遵守）

在已有模块约定之上，一个身体：

| 端口 | 方向 | 内容 |
|---|---|---|
| `state`、`say` | 输入 | 同现在 pet 的 |
| `express` | 输入 | 表情名；`x-doc` 列出形象有的表情 |
| `letters` | 输入，retain | 内核交来的全部信：`{"letters": [{"id","title","body","time","read"?}]}` |
| `go` | 输入 | `{"place": "mbp"}`：在本身体里换到这个位置 |
| `places` | 输出，retain | `{"here": "mbp" \| null, "places": [{"place", "since", "last_contact"?}]}`：这个身体此刻有哪些位置可去、在哪一处 |
| `call` | 输出 | `{"place": "phone"}`：有人在一个不在的位置上叫 Mindform 过来（比如点了"呼唤"） |
| `sent_off` | 输出，可选 | `{"place": "mbp", "by": "owner"}`：有人在所在的那一处把 Mindform 送走了（2026-12-02 加，见下） |
| `read` | 输出 | `{"id","title","time"}` |
| `text`、`touch` | 输出 | 同现在 pet 的 |

身体被停下时淡出，不留残影。

## pet

- **一处显示**：一个 face 连上时报一个位置名（face 自己的设置，默认取设备名，如 `mbp`）。同一时刻只有一个位置是"在"的，
  只有那里的 face 画出 Mindform；其他 face 连着，但窗口隐藏，菜单栏里写"Aki 在 phone"，并有"呼唤"（原叫"叫她过来"，→ `call`）。
- 没有位置是"在"的时候（刚启动、原来那处断了），第一个连上的 face 成为"在"，免得启动以后谁都看不见。
  "在"的那处断开超过 `settle_seconds`，`here` 变成 null，并在 `places` 里报告；Mindform 自己决定去哪。
- 信件不再由 pet 存（删掉 `letters.json` 的那套）：pet 只把内核交来的 `letters` 转给"在"的 face。
- 位置的切换是轻的：旧 face 淡出，新 face 淡入；说到一半的话和当时的表情跟过去。

### 实现时的取舍（pet，分支 C）

实现见 `mindkit/pet/module/README.md` 和 Design.md 的 `pet` 一节。和上面不同或上面没说的：

- face 在 `hello` 里用 `"x-place"` 报位置（不另设信号）；没报或名字不合规则（同内核：1 到 64 个 `A-Z a-z 0-9 . _ : -`）时
  以节点 ID 为位置，所以旧的 face（`pet-face`）照样能用。几个 face 可以报同一个位置，那一处“在”时它们都画出 Mindform。
- “只有在的 face 收到 state/say/express/skin/letters”靠 Patchbay 的按连接描述：别处的 face 只被提供 `presence`
  （`{"here", "name"}`，保留，发给所有 face），换位置时模块重新 `hello`，face 重新订阅、收到保留的状态、形象和信。
  “你不在这里”不是一个只给别处的信号，而是同一份 `presence`，face 拿它和自己的位置比。
- 一处在最后一个 face 断开后再留 `settle_seconds`（不只是“在”的那处）；“在”的那处走了，`here` 为空，已经连着的别处不被选中
  （只有之后最先连上的 face 会把 Mindform 带过去）。
- `places` 的 settle：连上、断开引起的变化等 `settle_seconds`；`go` 之后立即发（内核等它 10 秒）；模块启动后的第一份至多等 2 秒
  （否则向导的 300 秒让内核那一分钟的“带回记着的位置”落空）；只有 `last_contact` 变了不发。
- `faces` 输出去掉了：`places` 是它的超集，两个一起发会多叫醒一次。手册模板、早报职责里的 `pet/faces` 改成了 `pet/places`。
- `call` 同一处 10 秒内至多转一次；“在”的那处发来的 `call` 丢弃。别处的 `text`、`touch` 丢弃；`read` 哪一处来的都算
  （face 可能打开了它以前留着的信）。
- 跟过去的话和表情：最后说的那句话，还在气泡里时（按长短 3.5 到 40 秒，与 face 的气泡相同；模块不知道主人是否已经关了气泡），
  和还在脸上的表情（皮肤里的 `seconds`），等新那处的 face 重新订阅后发给它们。
- 模块被停下（SIGTERM：换了身体、重启）时先告诉所有 face“不在任何一处”，face 淡出而不是显示离线；面向 face 的连接随后断开。
  face 断线时保持断线前的样子：原来不在的仍不画，原来在的显示离线。
- 信：模块不存信，也不在内核交来之前给 face 发空的信件列表（否则 face 会以为信没了）。报 `read` 时按“同一 `id`、同一 `time`”
  去重，直到内核的 `letters` 说已读；内核交来信之前打开的先记着，信来了再对。
- 前端：设置里多了“位置”（默认取设备名：App 问 Rust 侧的 `hostname`，`Alices-MacBook-Pro.local` 变成
  `alices-macbook-pro`；浏览器里是 `browser`；地址里的 `&place=` 优先）。不在时 App 的窗口里不画 Mindform，信封也不在（淡出），
  窗口放过所有点击（不隐藏窗口，免得 WebView 被挂起、连接断掉；从菜单栏项打开设置、对话记录时窗口照常接点击），
  菜单栏项第一行写“Aki 在 phone”，下面是“呼唤”（原叫“叫她过来”）；浏览器里页面上写同样一行，带“呼唤”和“设置…”。
  不在时也不能打开信（信在 Mindform 的脚边）。从别处来到这里时，表情可能比形象先到，face 等形象到了再做出它。
- 手机（可选的那一项，做了）：face 的页面从 `mindkit/pet/mac/src/` 挪到 `mindkit/pet/module/web/`，成了模块的一部分，
  所以 `kit add`、`upgrade`、`repair`、镜像都带着它，不用另加机制；Mac App 的 `frontendDist` 指向它，`dev/` 的容器改为挂载
  `mindkit/pet`。模块在 `face_listen` 上对不是 WebSocket 握手的请求回答 `web/` 里的文件（不要密钥，页面里没有秘密）；
  页面以 `http(s)://…/?key=…&place=phone` 打开时连回同一个主机。触屏上点按是点击、按住头部移动是抚摸；没有右键菜单，
  设置只在 Mindform 不在这一处时从页面底部那一行进入。手机要连得到，主人得把 `face_listen` 发布出去，最好在 TLS 后面。

## 在与不在（2026-12-02，主人提的）

- **不在时的样子**：别处的 face 不再什么都不画，而是画形象的可选状态 `away`（比如一把空椅子，扫帚靠在一边），页面在旁边写
  “在 <位置> 那边”，哪里都不在时写“不在”（字由页面写，不画进图里，才能说出真实的位置）。为此 `skin` 也发给别处的 face
  （别处的 face 现在有 `presence` 和 `skin`）。形象可以给一个 `note` 点（`[x, y]`，默认同 `bubble`）说这行字贴在哪里。
  形象没有 `away` 时照旧：别处什么都不画。
- **来与去**：`here` 变了，原来那处演一遍 `leave`（不循环）再显示 `away`，新的那处演一遍 `arrive` 再回到状态；face 被告知
  Mindform 哪里都不在（送走、所在那处走了、模块停下）时也演 `leave`。形象没有它们时照旧淡入淡出。
- **呼唤**：“叫她过来”改叫“呼唤”。点了以后按钮写“呼唤中…”，`away` 的图上有一圈圈回声，直到 Mindform 来了这一处；
  60 秒还没来，短暂地写“她没有回应”再复原。呼唤中再点不再发信号。
- **送走**：在所在的那一处，菜单里（App 的右键菜单和菜单栏项、页面的菜单，不是一次随手的点击）有“送走”。face 在 `send_off`
  上告诉模块；模块让 Mindform 离开这一处（`here` 为空，两边演 `leave`），立即报告 `places`，并在 `sent_off` 上告诉内核
  `{"place", "by": "owner"}`。内核把它变成 `kernel/embodied` `{"from": "pet@mbp", "to": "pet", "by": "owner", "sent_off": true}`，
  把记着的位置清空（重启后不带回去），`sent_off` 本身不再交给 Mindform。之后“最先打开的那一处把她带过去”不适用于被送走的那一处
  （模块把它记在数据目录里，重启也记得）：别处最先打开的照旧带她过去；那一处只有她自己 `go` 过去（比如被呼唤以后）才回去。
- **刚来的位置**：内核不再按身体报告过的 `places` 拒绝 `pb go @位置`，而是发给身体，由身体在 `error` 上回答没有这一处
  （见上面内核的取舍）。

## 原生的 Mac 桌宠：拎起、走动、看一眼（2026-12-02，主人定下）

Mac 上的 face 换成原生 App（Swift、AppKit，`mindkit/pet/macos/`）；手机照旧用模块发的页面。实现见
`mindkit/pet/macos/README.md`、`mindkit/pet/module/README.md` 的 “The screen and the eyes”。

- **交互**：单击她是摸她（`touch` `{"kind": "pet", "seconds"}`，按下的时长）；按住拖动是拎着她走：拖动时演形象的 `lifted`
  （从背后拎着衣领，脚悬空、轻轻晃），放下时演一遍 `land`。透明的像素让点击穿过（按当前帧的 alpha 判断）。
- **悬停的按钮**：鼠标靠近她时，旁边淡入几个圆按钮：说话（一行输入框）、信、记录（对话记录）、送走、设置（她不在这一处时：
  呼唤、设置）；鼠标离开就淡出。别的时候桌面上只有她。“送走”点一下就送走（2026-12-02 主人取消了点两次的确认）；“信”只开信件，
  “记录”开对话记录。
- **位置与走动**（身体的新端口）：输出 `where`（保留）告诉 Mindform 她在屏幕上的哪里、在哪块屏幕、有哪些屏幕；连上、到了、
  被拎着放下、屏幕变了时报告，模块按 `where_seconds` 节流，只在变了时转。输入 `move` 让她走过去（形象的 `walk`，向左时镜像），
  不是瞬移，留在屏幕的可见范围里。
- **两个开关，默认都关**：设置和菜单栏里的「允许看桌面」「允许看摄像头」。输入 `look`（她所在屏幕的一张截图，ScreenCaptureKit，
  长边至多 1600 像素，JPEG）、`see`（摄像头的一帧，长边至多 1280）只在请求时各看一次，从不连续；看的时候她头上亮一只眼睛约两秒。
  开关关着时 face 在 `sight` 上回答错误，模块把它作为 `error`（“the owner has not allowed …”）交给 Mindform。
  输出 `sight` 带的是模块数据目录里的文件路径，不是图本身：大的数据不经内核。遥测开着时，Mindform 读这张图（工具的结果）会被记录。
- **形象**：可选的状态 `lifted`、`land`、`walk`，`skin-src` 给史莱姆和生成的形象都画出它们；没有它们的形象照常显示原来的样子。
- **手机的页面**不走、不看：它不订阅 `move`、`look`、`see`，模块在 `error` 上回答“那一处没有能做到的 face”。

## 躲在边上，走快一点（2026-12-02，主人定下）

- **躲在边上**：Mac 上的桌宠可以躲在屏幕的左边、右边或上边（可见范围的边：上边在菜单栏下面），只露出半个头和两只扒着边的手
  （形象的 `peek`；右边是它的镜像，上边是 `peek_top`）。鼠标靠近时她跳出来（`pop`、`pop_top`），是平常的样子，按钮照常淡入；
  鼠标走开几秒，她倒着演一遍 `pop` 缩回去。
- **怎么躲进去**：主人把她拎到屏幕边上放下（她画出来的部分碰到或越过那条边）；或者 Mindform 发 `move` `{"peek": "left" | "right" | "top"}`，
  她走到那条边再躲进去。**怎么出来**：主人把她拎走；`{"peek": false}`；或者别的 `move`（先跳出来再走）。Mindform 去了别处时她立刻出来，
  那里摆着她的椅子。躲在哪条边记在 face 的设置里，重启以后还躲在那里。
- **`where`** 多一个 `peek`：`null` 或那条边；躲着时（包括被鼠标叫出来的那几秒）矩形是躲着的位置，有一部分在屏幕外。节流照旧：
  她自己的 `move` 立刻报告，拎过去的至多 `where_seconds` 一次。
- **形象**：可选的 `peek`、`peek_top`（循环：半个头、两只手，偶尔眨眼、探一下）和 `pop`、`pop_top`（不循环：从躲着到站好，最后一帧和
  `idle` 一样）。`peek` 画的是左边：格子里画出的第一列就是那条边，face 把画出的部分贴着屏幕边放。`skin-src` 给史莱姆和生成的形象
  都画出它们。没有它们的形象躲起来时露出 `idle` 的一小部分（旁边露五分之二，上边露下面三分之一），没有 `pop` 时滑出来。
- **走快一点**：Mac 上走路的速度是一个常量（`Geometry.walkPace`，每秒 440 点，原来 160），`walk` 的帧按同样的倍数播得更快，脚步跟得上。
  形象的 `walk` 照旧按原来的步速画。

## 不做的（这一轮）

- 手机、手表的原生前端，Intercordial 身体，机器人。
- 自动换位置：内核和身体都不替 Mindform 决定去哪；线索给到，决定是 Mindform 的。
