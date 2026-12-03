# 手机与手表：随身的那一处

> **实验性**：iPhone 和手表的 App 不在第一个发布里，不受支持。

2026-12-02 主人定下：做 iPhone 和 Apple Watch 上的 Mindform，先写设计；先不买付费的开发者账号试一试。

这份文档是设计稿，等 Mindform 自己审过、主人定下待定的几件事以后再动手；做完的部分并入 `docs/Embodiment.md`、
`docs/Design.md` 和各自的 README，这里留下理由和取舍。它建立在 `docs/Embodiment.md`（唯一具身原则、位置、呼唤与送走、
在与不在）和 `mindkit/README.md`（身体的契约）之上，那里说过的这里不再重复。

## 为什么

唯一具身原则说：Mindform 同一时刻只在一处。到现在为止，这条原则几乎总是“在 mac”：手机的浏览器能打开一处位置，
但页面一锁屏就断，那一处五分钟后就没了。“在”还没有分量，因为“不在”时没有别处可去。

三台设备是三种在场：

| 设备 | 主人在做什么 | 她在那里是什么样子 |
|---|---|---|
| Mac（`pet@mac`） | 坐在桌前工作 | 桌面上的小人：走动、被拎起、看一眼屏幕；话在气泡里 |
| iPhone（`pet@phone`） | 出门：散步、办事、出游 | 揣在他口袋里；他拿出手机、打开她时，她在那里；能看他让她看的东西 |
| Apple Watch | 手腕上，什么也不用做 | 很小的在场：她来了、说话了，手腕上轻轻一下；抬腕看一眼她和她刚说的那一两句 |

有了手机和手表，“她现在在哪里”才是一个真的选择：他合上 Mac 出门，她可以留在桌上的空椅子边，也可以跟他走；
他在外面呼唤她，她决定来不来；他回到桌前，可以把她从口袋里送回桌面。

## 目标与不做的

目标：

1. iPhone 上的原生 App 是桌宠的一张脸，和 Mac 上的 Swift App 说同一个协议，共用同一份 PetCore。
2. App 不在前台时她也可以“在手机这一处”：随身的设备有“揣着”这个状态，不因为连接断了就消失（见“揣着”）。
3. 手表是手机那一处的另一张脸：抬腕看她、她说话时轻轻一下、口述回她一句、呼唤或送走。
4. 在又远又不稳的跨境线路上能用：慢、丢包、经常断（实测：200 ms、丢 10%、约 12 KB/s）。
   重连、续上、小的数据、形象和信在本地缓存。
5. 不要付费账号也能装上、用下去；有了付费账号以后加推送，不推翻前面的设计。
6. 手机才有的能力（大概位置、摄像头、语音输入、说出声、触感）每一样都在主人的开关后面，默认关，用的时候看得见。

不做的（这一轮）：

- 上架 App Store、给别人用。这是主人自己的设备上的身体；需要别人用时再说。
- 让 App 在后台一直连着：不放无声音频、不假装健身、不用 VoIP 的名义。做不到的就如实说做不到，等推送。
- 连续的位置、连续的画面、一直开着的麦克风。看、听、问位置都是一次一次的，主人开了开关才行。
- 手机上的 `move`、`where`、`look`：手机屏幕不是桌面，她不在上面走；iOS 也不让一个 App 截别的 App 的屏。
- 健康、专注模式、快捷指令的自动化：那是路线里的 `apple` 模块（第 4 阶段），不是这个身体。手机上只做
  “呼唤”“对她说”两个快捷指令，因为它们是这个身体的一部分。
- 取代 Zulip。急事走通路（Zulip 有推送），不走身体。身体上的话是在场的话，不是电话。

## 身体还是位置

### iPhone 是 pet 的一处位置，不是另一个身体

两种做法：

- **另一个身体**：新模块 `phone`，`pb go phone` 时内核停下 `pet`、启动 `phone`。
- **pet 的一处位置**：iPhone App 是 `pet` 模块的又一张脸，报位置 `phone`；`pb go @phone` 在同一个模块里换一处。

选后者。理由：

1. **不在的那处要看得见她在哪、要能呼唤她。** 换身体时旧模块被停下，它的 face 淡出，什么都不剩；Mac 上不会有
   “在 phone 那边”的空椅子，也没有“呼唤”。位置之间的这些（`presence`、`away`、`call`、`sent_off`、`arrive`、`leave`）
   pet 都已经有了，正是这次要的。
2. **换得轻。** 换位置是模块里的一次 `hello`，话和表情跟过去；换身体是停一个进程、起一个进程，一分钟起不来还要回退。
   她每天会在 Mac 和手机之间走好几次，应该是走过一个房间，不是搬家。
3. **能力不同不是另一个身体的理由。** 契约里的端口本来就是可选的，按 face 订阅：Mac 订阅 `move`、`look`，手机的页面
   不订阅，她得到 `error`。iPhone 订阅 `see`、`locate`，不订阅 `move`，是同样的事。
4. **形象、信、对话本来就是 pet 的。** 信由内核交给当前身体，模块转给所在那处的 face；换位置时信跟着到手机，不用另做。

什么时候才该是另一个身体：样子和交互根本不是桌宠的时候（Intercordial 里的她、机器人），或者一个身体要和桌宠同时
运行、各管一半的时候（违反原则，不做）。

位置名：iPhone App 默认报 `phone`（不取设备名：`alices-iphone` 不好念，`phone` 也是她已经记得的那一处）。
手机浏览器里的页面以后用 `browser`，或者干脆不再用。

### 手表默认和手机是同一处

手表可以是自己的一处（`pet@watch`），也可以是手机那一处的另一张脸。默认是后者：

- 手机和手表都在主人身上，是同一个人、同一个地方。分成两处，她就要在“口袋里”和“手腕上”之间选：选了手表，
  他拿出手机看到的是空椅子；选了手机，抬腕什么都没有。这个选择没有意义，只会让人困惑。
- 模块本来就允许几张脸报同一处，那一处“在”时它们都画出她。手表报 `phone`，就是“随身的那一处”的另一面。
- 手表连不了 WebSocket（见“手表”），它本来就只是一张轻的脸。

但位置是 face 自己的设置：主人把手表的位置设成 `watch`，它就是单独的一处，`pb go @watch` 有意义，协议不用改。
留着这扇门，默认不开。

## 揣着：不看的时候她还在

这是整份设计的中心。现在的规则是：一处有 face 连着就在，最后一个 face 断开 `settle_seconds` 以后就没了。
iOS 上 App 一进后台，几秒到三十秒内就被挂起，连接随之断掉（模块 10 秒一次 ping、20 秒没有回应就断开）；
现在的 `settle_seconds` 是 300，所以他把手机揣进口袋五六分钟后，`phone` 这一处就没了，在那里的她变成“不在任何一处”。
地铁里信号断一会儿也一样。这样“跟他出门”就不成立。

所以加一个状态：**揣着**（pocket）。

- 随身的 face 在 `hello` 里说 `"x-carried": true`（iPhone App 和手表说；Mac App 和浏览器不说）。
- 一处的所有 face 都断开了，而其中有随身的 face，这一处不在 `settle_seconds` 后消失，而是变成**揣着**：仍是一处位置，
  可以 `go` 过去，在那里的她仍然在那里。揣着的一处在 `pocket_seconds`（新设置，默认 43200，十二小时）里没有任何
  来自那一处的联系（连上、一次性的动作、带位置的 glance，见下）就消失，和现在的消失一样。
- 揣着的一处又有 face 连上，就是“打开着”。打开与揣着之间的变化和一处的来去一样，要稳定 `settle_seconds` 才在
  `places` 里报告：他掏出手机看一眼又放回去，不叫醒她。
- `places` 的条目多一个可选的键 `pocket`：揣着的话，是从什么时候起（稳定以后的那个时刻）。
  `{"here": "phone", "places": [{"place": "phone", "since": …, "last_contact": …, "pocket": 1764663000}, …]}`
- 她在揣着的那一处时说的话（`pb say`）照常送到模块，模块记下来（见“协议”的 `said`），他下次打开时看到
  “你没看的时候她说了：……”。**没有推送时这些话不会叫他**（见“iOS 的生命周期”）。
- “最先打开的那一处把她带过去”的规则不变：她哪里都不在时，iPhone App 打开就把她带到 `phone`。
  揣着的一处不算“打开”，不会自己把她带过去。
- 被送走的那一处（`sent-off.json`）的规则也不变。

她因此知道的事：手机这一处在、是不是揣着、从什么时候、最近一次他碰她或对她说话是什么时候。她据此自己决定去哪：
mac 合上了、手机揣着，她可以跟去手机；她在手机上而有事要他马上知道，就走通路（Zulip）。这些是她的判断，内核和模块
都不替她做。

内核（可选，第 1 阶段一起做）：环境那一行在所在之处揣着时写 `在 pet@phone（揣着）`，免得她每次都去翻 `places`；
手册里写一句：揣着时说出的话他要等拿出手机才看到。

## 协议：沿用 face 协议，加的东西

iPhone App 是一个普通的 face：`ws(s)://…/?key=…`、子协议 `patchbay.v1`、`hello` 里 `"x-place"`，订阅同名输出，
和 Mac 的 Swift App 完全一样（`mindkit/pet/module/README.md` 的 “Toward a face”）。旧的 face 不用改：下面每一项
都是加的，不说新东西的 face 照旧工作。

### 面向 face 的一面

| 加的 | 方向（对 face） | 内容 |
|---|---|---|
| `hello` 的 `"x-carried"` | — | `true`：随身的设备，断开后这一处变成揣着，而不是消失 |
| `hello` 的 `"x-expires"` | — | 这张脸的签名哪天失效（Unix 时间）。免费账号签的 App 七天后打不开；模块把它放进 `places` 的条目（`expires`），她可以提前一天提醒主人重装 |
| `digest` | 输出，retain，给每个 face | `{"skin": "<hash>", "letters": "<hash>"}`：形象和信的指纹。face 先订阅它，和本地缓存的比，不同才订阅 `skin`、`letters` |
| `said` | 输出，retain，给所在那处的 face | `{"said": [{"text", "time"}]}`：她**在这一处**说过的最近 20 句（24 小时内），最旧的在前。断开期间、揣着时说的话由它补上 |
| `show` | 输入，从所在那处 | `{"jpeg": "<base64>", "w", "h", "note"?}`：主人拍给她看、选一张给她看（“给她看”，见“手机才有的能力”） |
| `locate` | 输出，给所在那处订阅了的 face | `{"id"}`：问一次大概位置 |
| `location` | 输入 | `{"id", "lat", "lon", "accuracy", "area"?}` 或 `{"id", "error"}` |
| `tap` | 输出，给所在那处订阅了的 face | `{"pattern": "light" \| "double" \| "long"}`：她轻轻碰他一下 |
| `see` | 输出（已有） | 加可选的 `"facing": "back" \| "front"`，手机默认 `back` |

`digest` 的理由：现在每次重新订阅，模块都把整份形象（一个人形的 `look/` 约 124 KB，作为信号约 170 KB）和全部信再发一遍。
在 12 KB/s 的线上，光形象就是十几秒，手机一天要重连几十次。Mac 的 App 按 `hash` 缓存形象，但仍然要收完一遍才知道
没变。`digest` 让它在一次往返里知道。PetCore 的 `Link` 现在一连上就订阅所有输入，要改成：有些输入按需订阅
（`Link.subscribe(_:)`、`Link.lazy`）。

`said` 的理由：`say` 不是保留的，断开的那几秒、揣着的那几个小时里她说的话 face 收不到。模块现在只在换位置时带上
“最后一句还在气泡里的话”。`said` 只给她所在那处、只含她在那一处时说的话：她在 mac 时说的话不出现在手机上，
和“只有在的那处听得见她”一致。Mac 的 App 也可以用它补上对话记录里断开时漏掉的。

### 面向 Mindform 的一面（身体的契约，可选的端口）

| 端口 | 方向 | 内容 |
|---|---|---|
| `places` | 输出（已有） | 条目多可选的 `pocket`（揣着，从何时起）、`expires`（那一处的 App 何时失效） |
| `locate` | 输入，可选 | `{}`：问一次所在那处的大概位置；主人没开「允许知道大概位置」、App 不在前台而且没有授权“使用期间以外”时，在 `error` 上回答 |
| `location` | 输出，可选 | `{"place", "lat", "lon", "accuracy", "area"?, "at"}`：大概位置。坐标是 WGS-84，保留两位小数（约一公里），`accuracy` 是米；`area` 是设备反查的地名（“东京都港区”） |
| `tap` | 输入，可选 | `{"pattern"}` 或 `{}`（`light`）：轻轻碰他一下：手表上一下触感，手机上一下震动。主人没开「允许她碰我」、那一处没有能做到的 face 时在 `error` 上回答 |
| `see` | 输入（已有） | 可选 `{"facing": "back" \| "front"}`。手机上 App 不在前台时 iOS 不让用摄像头：`error`（“the phone is in his pocket”） |
| `sight` | 输出（已有） | `kind` 多一种 `photo`：主人自己拍给她、选给她的，带 `"by": "owner"` 和可选的 `note`（他附的一句话）。不经她请求，不受「允许看摄像头」约束：是他给她看 |

`move`、`look`、`where` 手机不订阅，照现在的规则回答 `error`。

### HTTP：不连 WebSocket 时

手表、小组件、后台刷新、快捷指令都只有几秒的运行时间，或者根本不让开 WebSocket。模块在 `face_listen` 上已经回答
非握手的 HTTP 请求（发 `web/` 的页面），再加三个：

| 请求 | 内容 |
|---|---|
| `GET /glance?place=phone[&wait=25&etag=…]` | 一眼看过去：`{"name", "here", "place", "since", "pocket"?, "skin": "<hash>", "etag"}`；`here` 是 `place` 时还有 `"state"`、`"said"`（最近 5 句）、`"letters": {"unread", "latest"}`。别处只得到“她在哪”，和别处的 face 一样。带 `wait` 是长轮询：有变化或 `wait` 秒到了才回答（至多 30）。**不算 face 连上**：不让一处出现、不把她带过去；揣着的那一处被 glance 时续上它的 `pocket_seconds` |
| `GET /skin` | 和 `skin` 信号一样的 JSON，`ETag` 是 `hash`；`If-None-Match` 相同时 304 |
| `POST /act` | `{"place", "input": "text" \| "touch" \| "call" \| "send_off" \| "read" \| "show", "data"}`：一次性的 face。模块当作那一处的一张随身的脸连上、送出这一个输入、离开：规则和真的 face 一样（一处出现、`call` 前先报 `places`、别处的 `text` 丢弃……），离开后那一处是揣着 |

认证：这三个和 WebSocket 握手都接受 `Authorization: Bearer <PET_KEY>`，也照旧接受 `?key=`。原生 App 一律用请求头：
密钥在地址里会进反向代理的访问日志（公网入口那台机器的 Caddy、nginx）。

为什么不让手表、小组件也以 WebSocket 连一下就走：那样它们就是 face，连上就让一处出现，她哪里都不在时小组件的
一次刷新会把她拽到手机上。看一眼不该是在场；动一下（呼唤、说一句、摸）才是。

## 架构

### 仓库里

```
mindkit/pet/
  core/            PetCore：Swift package（macOS 14、iOS 17、watchOS 10），从 macos/Sources/PetCore 挪出来
    Package.swift
    Sources/PetCore/   Patchbay.swift（Link）、Places.swift、Skin.swift、Animator.swift、Geometry.swift，
                       新增 Glance.swift（HTTP 的 glance、skin、act，async/await）、Cache.swift（形象、信、said、发件箱）
    Tests/PetCoreTests/
  macos/           Mac App，Package.swift 改为依赖 .package(path: "../core")；仍然只要 Command Line Tools
  ios/             Xcode 工程：iPhone App、Watch App、两个小组件扩展
    MindformPet.xcodeproj      Xcode 16 的“同步文件夹”，工程文件小，合并不吵
    Shared/          iOS 和 watchOS 共用的 SwiftUI：PetView（画她）、BubbleView、AwayView（空椅子、注、回声）
    Phone/           App、设置、配对（扫码）、信件、对话记录、能力（Location、Camera、Voice、Speech、Haptics）
    Watch/           手表 App
    Widgets/         iPhone 的小组件（主屏、锁屏）
    WatchWidgets/    表盘的复杂功能（WidgetKit）
    Config/Signing.example.xcconfig    DEVELOPMENT_TEAM、BUNDLE_PREFIX；复制成 Signing.xcconfig（不进 git）
    README.md
```

- PetCore 现在只依赖 Foundation、CoreGraphics、ImageIO（`Geometry.swift` 也只是 CGRect 的算术），iOS 和 watchOS 上
  都能编译，挪出来不用改代码，只改 `platforms`。Mac 的 `scripts/bundle.sh`、`scripts/test.sh` 照旧工作。
- `Link` 用 `Timer` 和主队列上的 `URLSession` 回调：在 App 里没问题；小组件和手表不用它，用 `Glance`。
- 为什么另开 `ios/` 而不放进 `macos/`：iOS、watchOS 的 App 只能用 Xcode 构建和签名（要 Info.plist、entitlements、
  provisioning、扩展的嵌入），SwiftPM 的命令行做不了；Mac App 坚持只要 Command Line Tools，两边不要互相拖累。
- 不用 XcodeGen 之类：多一个工具要装。Xcode 16 的同步文件夹让 `.pbxproj` 不再列每个文件，提交工程文件就够了。

### 画她

- SwiftUI：`TimelineView(.animation(minimumInterval: 1 / fps))` 里按 `Animator` 选层和帧（和 Mac 的一样：
  反应 → 表情 → 状态；来去时 `arrive`、`leave`），`Image(decorative: cgImage, scale: 1).interpolation(.none).resizable()`，
  整数倍放大（形象的 `scale`，或者铺满宽度的整数倍）。最近邻，不模糊。
- 帧率按形象的 `fps`（2 到 8），不要 60 Hz 地重画：省电。App 不在前台时不画。
- 手机上的画面：她站在一块安静的地上，占屏幕的上半；气泡在她头上（形象的 `bubble` 点）；没读的信是她脚边的信封；
  底下一行：说话（输入框；开了「听」时旁边一个按住说话的麦克风）、信、呼唤或送走、设置。
  点她是摸（`touch` `{"kind": "pet", "seconds"}`，按住的时长）；在头上（形象的 `touch` 区）来回划是抚摸，同 `petted`。
  她不在这一处时是 `away`（空椅子、扫帚），旁边写“在 mac 那边”或“不在”，按钮是“呼唤”，呼唤中有一圈圈回声，
  和 Mac、页面一样（`Caller`、`Presence` 在 PetCore 里，直接用）。
- 送走要确认：从“…”菜单里选，再按一次“送走她”。手机上随手一碰太容易。
- 连不上时，画最后知道的样子，灰一点，上面写“连不上 · 上次她在 mac 那边（3 分钟前）”；不要假装她在。

## iOS 的生命周期

### 各个状态下发生什么

| App 的状态 | 连接 | 她在手机这一处时 | 她在别处时 |
|---|---|---|---|
| 前台 | WebSocket 连着，`Link` 照常 ping、重连 | 画她，话、表情、信即时 | 空椅子、“在 X 那边”、呼唤 |
| 刚进后台 | 申请几秒的后台时间（`beginBackgroundTask`）：送出没送完的 `read`、`text`，主动关掉连接（1000） | 模块那边这一处变成揣着（稳定后报告） | — |
| 挂起 | 没有连接，什么都不运行 | 她的话在模块的 `said` 里等着 | — |
| 后台刷新（系统决定什么时候） | `GET /glance?place=phone`，几秒 | 有新的话：一条本地通知“Aki：……”；她是刚来的：“Aki 来你身边了”（可关）；刷新小组件 | 刷新小组件 |
| 被手表叫醒（见“手表”） | 不连 WebSocket，手表自己走 HTTP | — | — |
| 被杀掉、过期 | 没有 | 这一处揣着，`pocket_seconds` 后消失 | — |

- 回到前台：`scenePhase` 变成 `active` 时 `Link.nudge()`；先画缓存（形象、最后的 `presence`、信），再连。连上以后
  收 `digest`，形象没变就不收形象；收 `said`，有他没看过的就在气泡下面列出来（“你没看的时候她说了”），一句一句可以点开。
- 网络变了（`NWPathMonitor`：Wi-Fi 和蜂窝之间、出了地铁）：`nudge()`，不等退避。
- 本地通知只在 App 有机会运行时才能发：前台（不发，他正看着）、刚进后台的那几秒、后台刷新。**没有推送，模块叫不醒手机**。
  后台刷新（`BGAppRefreshTask`）的时机由 iOS 按他的使用习惯定，一天几次到十几次，可能好几个小时一次，不能指望。
  她要知道这一点：揣着时说的话，大多数时候要等他自己拿出手机。急事走 Zulip。

### 告诉她什么

| 她收到的 | 什么时候 |
|---|---|
| `places`：`phone` 出现、`pocket`、`expires`、`last_contact` | 和现在一样，变化稳定 `settle_seconds` 后；打开与揣着之间的变化也一样要稳定 |
| `pet/call` `{"place": "phone"}` | 他在手机上（App、小组件、快捷指令、手表）呼唤她 |
| `kernel/embodied`（`sent_off`） | 他在手机上把她送走 |
| `pet/text`、`pet/touch`、`pet/read` | 和 Mac 上的一样，只从她所在的那一处 |
| `pet/sight`（`photo`，`by: owner`） | 他给她看了一张 |
| `pet/location` | 她问了，而且他允许 |

App 打开、合上本身不单独叫醒她：只在稳定以后作为 `places` 的变化告诉她。他看没看她，她只知道到这个程度。

### 从手机呼唤

- App 里：她不在这一处时按“呼唤”，`call`。
- 小组件上的按钮（iOS 17 的交互小组件，`AppIntent`）、快捷指令和 Siri（“呼唤 Aki”）、操作按钮：不打开 App，
  意图在后台跑几秒，`POST /act` `{"place": "phone", "input": "call"}`。之后 `phone` 是揣着的一处，她来了就在他口袋里。
- 另一个快捷指令“对 Aki 说……”：`POST /act` 的 `text`；她不在手机这一处时这句话被丢弃（和别处的 `text` 一样），
  所以这个意图先 glance，她不在时回答“她在 mac 那边，先呼唤她？”。
- 呼唤以后 60 秒没来，App 里照旧“她没有回应”；从小组件、快捷指令呼唤的不等回音。

### 小组件

- 主屏（小、中）和锁屏（圆形、矩形、一行）：她在哪（“在你身边”“在 mac 那边”“不在”）、在手机这一处时她最后说的一句、
  没读的信几封；按钮“呼唤”。
- 小组件的时间线自己 `GET /glance`、`GET /skin`（只取一帧 `idle` 和一帧 `away`，按 `hash` 缓存在自己的容器里），
  不依赖和 App 共享的 App Group：免费账号能不能用 App Group 没有把握（见“需要在真机上验证的”）。
  App 知道有变化时 `WidgetCenter.shared.reloadAllTimelines()`；其余按 iOS 给的预算刷新（大约一天几十次）。
- 锁屏小组件是单色的：用 `idle` 第一帧的剪影（`widgetAccentable`），不是彩色像素画。

### 有了付费账号以后

- **推送（APNs）**：她在手机这一处、这一处揣着时，她说的话变成一条通知；她来到手机时一条安静的通知（可关）。
  通知会镜像到手表，手腕上就有了那一下触感，不用手表 App 开着。AirPods 戴着时 Siri 可以把它读出来（“播报通知”）。
- 推送的内容要经过苹果：通知里放密文，手机上的 Notification Service Extension 用配对时存在钥匙串里的钥匙解开，
  苹果只看到“Aki 说了一句话”。
- 谁来发：模块要对 `api.push.apple.com` 说 HTTP/2，用 `.p8` 钥匙签 ES256 的 JWT。镜像里的 Python 标准库两样都没有；
  可选的做法：镜像里的 `curl --http2` 加一段 P-256 签名（`lib/` 里已经有纯 Python 的 secp256k1，P-256 同理）；
  或者把发推送放在公网入口那台机器上的一个小服务里，模块经隧道交给它。到时候再定。
- **实时活动和灵动岛**：她在手机这一处时，灵动岛里一个小小的她和“在你身边 · 1:23:45”（计时自己走，不用更新）；
  推送更新她最后说的那句。实时活动的数据有 4 KB 的上限，人形 `idle` 的一帧 PNG 不到 1 KB，可以直接放进去，
  不需要 App Group。没有推送也能开，但她离开以后它不知道，只能靠 `staleDate`（半小时后变灰、写“上次知道”）；
  所以第 3 阶段再做，主人想要的话第 2 阶段可以先做这个半诚实的版本（见“待主人定的”）。
- **TestFlight**：构建 90 天有效，手机上自己装、自己更新，不用每周连 Xcode。

## 手机才有的能力

每一样都在设置的「隐私」一页里，一个开关一样，**默认都关**；开着的那几样在主画面的角上有一个小图标常亮；
用的那一刻她头上亮相应的记号（和 Mac 上的眼睛一样），iOS 自己的指示（摄像头的绿点、麦克风的橙点、定位的箭头）照旧。
「隐私」一页的底下列出最近 20 次她看了什么、问了什么位置（时间、哪一样，不存图和坐标），他随时能查。

| 开关 | 端口 | App 不在前台时 | 记号 | 说明 |
|---|---|---|---|---|
| 允许知道大概位置 | `locate` → `location` | 只有 iOS 授权了“始终”才行；默认只要“使用 App 期间” | 头上一枚小图钉 | 一次一次地问，不连续；“精确位置”关着（约几公里），坐标再取两位小数；`area` 由手机反查 |
| 允许看摄像头 | `see`（`facing`） | 不行（iOS 不让），`error` | 眼睛 | 一帧，长边至多 1280，JPEG；默认后置：手机举在手里时她看的是他看的东西 |
| 听（按住说话） | 结果是 `text` | 不行 | 耳朵 | 用 iOS 的语音识别（`SFSpeechRecognizer`，能在设备上识别时只在设备上），送出去的只有文字，不送声音。键盘上的听写不用开这个开关 |
| 说出声 | 读 `say` | 不读 | 气泡旁一个小喇叭 | `AVSpeechSynthesizer`，设备上合成；只在 App 前台时读；静音键打开时不读 |
| 触感 | `tap`；她来了、说话时轻一下 | 不行（手机上）；手表见下 | 无 | 手机上 `UIImpactFeedbackGenerator`，只在前台 |
| 允许她碰我 | `tap` | 手表 App 在前台时才到 | 无 | 和“触感”分开：一个是 App 自己的反馈，一个是她主动碰他 |

另外一样不要开关的：**给她看**。底下一行的“…”里有“拍给她看”“选一张给她看”，可以附一句话，经 `show` 送去，
她收到 `sight`（`photo`，`by: owner`）。这是他主动给的，不是她看的；照片在手机上压到长边 1280（线差时 1024），
约 150 到 250 KB，送的时候有进度，断了重送。路上看到的东西，都是这样给她看的。

隐私和遥测：

- 她收到的一切都进主人的遥测（`[telemetry]` 开着时）：位置的信号、她读的照片（作为读文件的结果）、语音转成的文字。
  手机上的开关管的是她能不能拿到，不管拿到以后记不记。只取两位小数的坐标，也是为了遥测里的位置记录是“城区”而不是“门牌”。
- 她知道的他的位置是关于他的事：照手册的“与人相处”，不告诉别人，除非他要她这么做。合并时在手册里加一句。
- 开关的状态存在手机上，不告诉模块，也不告诉她；她问了而开关关着，得到的 `error` 写着“主人没有允许”，和 Mac 一样。

“说出声”用哪个声音：系统的中文声音很多，选哪个是她的事，和她的样子一样属于她。建议在 `look/skin.json` 里加一个可选的
`voice`（`{"lang": "zh-CN", "name": "Tingting", "rate": 0.5, "pitch": 1.1}`），face 找不到这个声音时用系统默认。见“待主人定的”。

## 手表

### 它是什么

一个 watchOS 10 的 SwiftUI App，随 iPhone App 一起装（同一个 Xcode 工程里的 Watch App 目标）。它是手机那一处
（默认 `phone`）的另一张脸，但不是 WebSocket 上的 face：

- watchOS 只在少数情况下允许“底层网络”（`URLSessionWebSocketTask` 算在里面）：正在播音频、通话的 App。
  一个桌宠两样都不是，硬要开就是骗系统。普通的 HTTP 请求（`URLSession` 的 data task）是允许的。
- 所以手表只用 HTTP：抬腕时 `GET /glance`（打开期间用 `wait` 长轮询，有变化即刻回来），动作用 `POST /act`。
  它自己走网络：手机在身边时经手机的蓝牙转出去，不在时走 Wi-Fi 或蜂窝（有蜂窝版时）。
- WatchConnectivity 只用来从手机把设置同步过去（地址、密钥、位置、开关：`updateApplicationContext`），
  不用来转发信号。这样手机的 App 挂起、过期、没装都不影响手表；也只有一条路要调。

手机的 VPN 管不管从手机转出去的手表流量，没有把握：这又是一个用公网 TLS 入口那条路（见“网络与安全”）而不是 Tailscale 的理由。

### 画面

- 上半是她：形象的当前状态，`scale` 按表盘宽度取整（45 mm 的表 48 px 宽的格子是 3 倍）；不在时是空椅子和一行“在 mac 那边”。
- 下面是她在这一处时最后说的一两句（`said` 的最后一句，长了截断，点开看全），没读的信几封（只显示标题，信在手机上读）。
- 按钮：说话（系统的输入：口述、随手写、表情），呼唤或送走（送走要确认），点她是摸。
- 常亮显示（手腕放下、`isLuminanceReduced`）时不动画，只画一帧，暗一些；长轮询放慢到一分钟一次。

### 那一下触感

| 什么时候 | 触感 | 条件 |
|---|---|---|
| 她来了手机这一处 | `.start` | 手表 App 在前台（抬着腕，或刚放下、还是最前的 App） |
| 她在这一处说话 | `.notification` | 同上 |
| 她 `tap` 他 | 按 `pattern` | 同上，且开了「允许她碰我」 |
| 他的话、呼唤送出去了 | `.click` | — |

没有推送时，手表 App 不在最前时什么都收不到：手腕上的那一下只在他刚看过手表的那几分钟里有（watchOS 的“返回表盘”
可以设成一小时，那么一小时里都有）。有了推送，手机上的通知自己镜像到手表，任何时候都有。这是免费账号和付费账号
在手表上的主要区别，要如实告诉主人，也写进她的手册。

不用 `WKExtendedRuntimeSession`、健身会话之类让 App 一直醒着：它们各有用途（正念、理疗、健身），桌宠不是。

### 表盘

- WidgetKit 的复杂功能（watchOS 10）：一行（“Aki 在你身边”“Aki 在 mac”）、圆形（她的剪影，不在时是椅子）、
  矩形（剪影和最后一句）、角落。智能叠放里也放一个。
- 时间线自己 `GET /glance`；手表 App 知道有变化时 `reloadAllTimelines()`。表盘的刷新有预算（大约一天几十次），
  所以表盘上的“在哪里”可能晚一点，点开 App 才是准的。

## AirPods（2026-12-02，主人的愿望）

主人想要的四样：

1. **按住说话**：按住 AirPods 的柄对她说一句，松开送出去（作为 `text`，标 `"via": "voice"`）。
2. **把她的话念出来**：她在手机这一处说的话，从 AirPods 里念给他听（她自己选的声音，见“待主人定的”第 6 条）。
3. **播报通知**：她揣着时说的话、她来了，通知到了就念出来。
4. **用头部动作回答是非**：她问一句“是不是……？”，他点头或摇头，她收到“是”或“不是”。

**不要 Siri**：这四样都不经过 Siri，也不用“嘿 Siri”。这一节排在第 2 阶段之后，能做的部分并入第 3 阶段。

没有真机试过，下面每一条都是**没有把握**的估计，开始做时先在真机上试：

- **念出来**：App 用 `AVSpeechSynthesizer` 在设备上合成，戴着 AirPods 时声音自然从 AirPods 出来。不需要付费账号；
  但只在 App 运行时（前台，或刚进后台的那几秒）能念。揣着时要念，就要推送叫醒手机，那是第 3 阶段的事。
- **按住柄说话**：AirPods 的按柄由系统管（降噪切换、Siri），普通 App 大概收不到“按住”这件事；能收到遥控事件的
  只有正在放音频的 App，而“不放无声音频”是这份设计不做的。可行的近似：在 App 里、手表上按住说话，用 AirPods 的麦克风。
  有没有不经 Siri、给第三方 App 的按柄入口，要查当时的系统（iOS 27）再定。
- **播报通知**：iOS 的“播报通知”是 Siri 的功能，和“不要 Siri”冲突；不用它，就只能由 App 自己念，而没有推送时
  App 揣着就不运行。所以这一样大概要等付费账号和推送，而且即使有了推送，Notification Service Extension 也不能放声音。
  最可能的样子：有推送以后，通知到了他看一眼手表或手机，App 在前台时念；“到了就念”要另想办法或接受 Siri 播报。
- **点头、摇头**：`CMHeadphoneMotionManager`（iOS 14 起）给 App 头部的姿态，App 自己判断点头还是摇头；
  不需要付费账号，要 `NSMotionUsageDescription`。要支持姿态的 AirPods（AirPods Pro、AirPods 3 代以后、AirPods Max），
  主人的是哪一副还没问；App 不在前台时能不能收到姿态没有把握。协议上是她问时附上“等点头或摇头”，face 把答案作为 `text`
  （`"via": "head"`，“是”或“不是”）送回；这个形状到时候再定。

## 网络与安全

### 路线

现在：`pet` 模块把 `face_listen` 发布在宿主机的 Tailscale 地址上（`publish`），Mac 经 Tailscale 以 `ws://` 连。
手机要连，有两条路，App 两条都记着，按顺序试，先通的那条留着用，下次先试它：

1. **Tailscale**：手机装 Tailscale，`ws://<宿主机的 Tailscale 地址>:8716/`。WireGuard 已经加密，不用 TLS。
   缺点：iOS 同一时刻只能开一个 VPN，主人同时要用别的 VPN 时两者打架；跨境或受限的网络上常常打不通直连，走 DERP 中转，慢而不稳。
2. **公网的 TLS 入口**（推荐作为主路）：一台公网机器（比如放 Nostr 中继的那台）上，Caddy 或 nginx 在 443 上终止 TLS，
   `wss://pet.<域名>/` 经机器之间的 Tailscale（或 WireGuard）转到宿主机的 `face_listen`。手机不用装任何东西；
   标准的 443 和正规证书在受限的网络上不容易被干扰（同 `system/relay/README.md` 的“两地都连得上”）。
   同一台机器也可以放 Nostr 中继。它到主人那边的线路要先测，丢包多就换一个地方。
   访问日志里不记查询串，原生 App 本来就用 `Authorization` 头。

ATS：`wss://` 不用例外；`ws://` 到 Tailscale 的 IP 地址不受 ATS 限制；到 MagicDNS 的名字（`*.ts.net`）要在 Info.plist 里
给这一个域名例外，不开 `NSAllowsArbitraryLoads`。

### 配对

- Mac App 的设置里加“配对手机”：显示一个二维码，内容是 `mindform-pet://pair?a=<地址1>&a=<地址2>&k=<密钥>&p=phone&n=Aki`。
  二维码默认是模糊的，点一下才显示，30 秒后再模糊（密钥在里面）。手机 App 第一次打开就是扫码的画面
  （`AVCaptureMetadataOutput`，只为扫码要摄像头权限，不是「允许看摄像头」）；也可以用相机扫，自定义 URL scheme 打开 App
  （免费账号能用 URL scheme，用不了通用链接）。
- 没有 Mac 时：`mindform pet pair --address wss://… [--address …]` 在宿主机终端打印同样的链接（装了 `qrencode` 时也打印二维码）。
  这是 boot 工具的一个小命令，和别的命令一样不联网。
- 手机 App 把密钥存进钥匙串（`kSecAttrAccessibleAfterFirstUnlock`：后台刷新和小组件也读得到；不进 iCloud 钥匙串），
  地址和位置存在 `UserDefaults`。手表由手机同步过去，存进它自己的钥匙串。

### 密钥

现在所有 face 共用一个 `PET_KEY`。手机会被带出门、会丢，丢了以后要换密钥，Mac 也得重新配对。第 1 阶段照旧用
`PET_KEY`；第 2 阶段建议改成每台设备一把（模块的数据目录里存 `faces.json`：哈希过的钥匙、位置、名字、配对时间；
`mindform pet pair` 发一把新的，`mindform pet revoke <名字>` 吊销一把），`PET_KEY` 留作主钥。见“待主人定的”。
位置仍然由 face 自报（`docs/Design.md` 的“未指定与未实现”）；有了每台设备一把钥匙，模块可以把钥匙绑到位置上。

### 断了以后

- `Link` 的退避（1 秒到 30 秒）不变；在蜂窝网上 `connectTimeout` 从 10 秒放宽到 20 秒（丢包的线上 TLS 握手加
  WebSocket 升级加 `hello` 要好几个来回）。
- 续上靠保留的输出：重连后 `presence`、`state`、`digest`、`said` 一来，画面就和断之前接上；形象和信只在 `digest` 变了时重收。
  不发明会话恢复的协议。
- 发件箱：`read` 在本地排着，连上以后补送（PetCore 的 `Letters.pending` 已经这样做）；`touch` 断了就算了；
  `text` 不排队补送：断着时打的字留在输入框下面，标“没送到”，点一下重送。几个小时以后才到的一句话，会被她当成现在的话。
- 给她看的照片断了重送整张（几百 KB，不值得分块续传）。

### 离线时有什么

- 形象（按 `hash`）、信（全部，可以读；已读的先记在本地）、对话记录（她在这一处说的、他说的，存在 App 的文件夹里）、
  最后的 `presence` 和时间。打开 App 时先画这些，一秒内看到她。
- 不缓存：她看过的图、位置。

### 电

- 前台：一条 WebSocket，ping 由模块 10 秒一次（手机只回 pong）；画面按形象的帧率。
- 后台：什么都不连。后台刷新一次一个小的 HTTP 请求。
- 手表：只在 App 打开时长轮询；常亮时一分钟一次；表盘按预算。

## 构建与分发

### 没有付费账号（现在）

主人在 Mac 上装 Xcode；用自己的 Apple ID 登录（Xcode › Settings › Accounts），得到一个 Personal Team。

1. `cp mindkit/pet/ios/Config/Signing.example.xcconfig mindkit/pet/ios/Config/Signing.xcconfig`，填 `DEVELOPMENT_TEAM`
   和一个只属于他的 `BUNDLE_PREFIX`（bundle ID 全世界唯一，例如 `io.<他的域名>.mindform`）。
2. iPhone 和手表打开开发者模式（设置 › 隐私与安全性 › 开发者模式，重启）；手机第一次用线连 Mac，在 Xcode 的
   Devices 里勾“通过网络连接”，以后可以不插线。
3. Xcode 里选 `MindformPet` 方案、选手机，Run。手机上第一次要在 设置 › 通用 › VPN 与设备管理 里信任这个开发者。
   手表 App 随 iPhone App 装上（手表要已配对、开着开发者模式；第一次装手表常常很慢，耐心等或重试）。

限制和对策：

| 限制 | 对策 |
|---|---|
| 签名七天后失效，App、小组件、表盘都打不开 | 每周在 Xcode 里重新 Run 一次（数据、钥匙串都在，不用重新配对）。App 在 `hello` 里报 `x-expires`，她在 `places` 里看得到，提前一天提醒他 |
| 没有推送（APNs） | 本文的“揣着”“后台刷新”“长轮询”都是为它设计的；推送是第 3 阶段 |
| 一台设备上同时装的免费签名 App 有个数限制，一周内能注册的 App ID 也有限 | 这套是 4 个 bundle（App、手表 App、两个小组件扩展），重新构建不会注册新的；别的自签 App 要让一让 |
| 有些能力用不了（推送、iCloud、通用链接；App Group 不确定） | 设计不依赖它们：小组件自己取数据，配对用 URL scheme |

可选：AltStore / SideStore 能在后台替他每周重签（要在 Mac 上跑 AltServer、交出 Apple ID 的密码给它）。
是第三方的东西，默认不用；主人嫌每周 Run 一次麻烦时再说。

### 有了付费账号以后

- 改 `Signing.xcconfig` 的 `DEVELOPMENT_TEAM`；bundle ID 可以不变（换团队时要重新注册，免费团队注册过的要先放掉）。
- 推送：开 Push Notifications 能力，生成 `.p8` 钥匙，作为模块的密钥（`APNS_KEY`、`APNS_KEY_ID`、`APNS_TEAM_ID`，
  `mindform secret set`）；App 拿到设备的推送令牌后在 `hello` 里报 `x-push`，模块记在数据目录里。
- App Group：App、小组件、Notification Service Extension 共享缓存和钥匙。
- TestFlight：Archive、上传，手机上用 TestFlight 装，90 天一换；不用每周连 Xcode。也可以只用“开发”签名，一年一换。

## 分阶段

### 第 0 步：模块和 PetCore（不要 Xcode，现在就能做）

在仓库里、容器和 Mac 的 Command Line Tools 上就能做完、测完的部分：

- `pet` 模块：`x-carried` 和揣着（`pocket_seconds`）、`places` 的 `pocket` 和 `expires`、`digest`、`said`、`show`、
  `locate` / `location`、`tap`、`see` 的 `facing`、`Authorization` 头、`GET /glance`（含长轮询）、`GET /skin`、`POST /act`。
  页面（`web/`）不用改。
- 内核（可选）：环境那一行的“（揣着）”。
- PetCore 挪到 `mindkit/pet/core/`，加 iOS、watchOS 平台；`Link` 的按需订阅；`Glance`；`Cache`。Mac App 改用 `digest`、`said`。

验收：

- `tests/test_pet.py` 覆盖：随身的 face 断开后这一处变成揣着、`pocket_seconds` 后消失、glance 续上它；揣着的一处能 `go`；
  打开与揣着的变化等 `settle_seconds` 才报告；`said` 只含在那一处说的话；glance 在别处只说她在哪、不让一处出现、
  不把她带过去；`/act` 的 `call` 从没报告过的一处先报 `places`；密钥错的 `/glance`、`/act` 是 401；`Authorization` 头和 `?key=` 都认。
- `scripts/test.sh` 过；Mac App 用新的 PetCore 构建，第二次连上时日志里没有再收一遍形象。
- 现有的测试照旧全过。

模块一侧做完时（2026-12-03，分支 `mobile-0`）的取舍，上面没有写到的：

- `face_listen` 上先是模块自己的一个小 HTTP 前端：页面、`/glance`、`/skin`、`/act` 由它回答，WebSocket 握手原样转给
  只听 127.0.0.1 的节点服务器。websockets 只认 GET，而且握手有时限，`POST /act` 和长轮询都做不到。
- 路径只看最后一段（`/aki/glance` 也是 `/glance`），反向代理可以带前缀。
- 给 face 的 `letters` 多一个 `hash`（和 `digest` 里的相同）：face 把它和信一起存，不用自己算。
- `digest` 在没有形象、内核还没给信时是 `null`；`null` 或缺的键都算“不同”。
- 揣着从什么时候起：头一回告诉她的那个时刻；从没以“打开”告诉过她的一处（第一次打开 App 很快又合上），直接以揣着告诉她，
  时刻是最后一个 face 断开时。打开不到 `settle_seconds` 又揣回去，`pocket` 不变，不叫醒她。
- `/act` 的回答是 200 `{"passed", "here", "why"?}`（这一下有没有到她那里、为什么没有），格式不对是 400。
  `/act` 来的新一处直接是揣着（它连上就走），所以 `call` 之前报的 `places` 里它已经带着 `pocket`。
- 一处揣着时她让那里 `see`、`locate`、`tap`、`move`，`error` 写“phone is in his pocket”。
- `tap` 的“主人没有允许”和“做不到”不分：face 只在开关开着时订阅 `tap`。
- glance 的长轮询没变时到点回 200、`etag` 不变（不回 304）。

### 第 1 阶段：iPhone 的 MVP

- iPhone App：配对（扫码、手填）、画她、气泡、摸、打字、信（离线可读）、对话记录、`said` 补上、空椅子与呼唤、送走、
  断线时的样子；“揣着”；后台刷新和本地通知；给她看；「隐私」一页和五个开关（位置、摄像头、听、说出声、触感）。
- 先用 Tailscale（主人定的）；公网的 TLS 入口以后再加。
- 文档：`mindkit/pet/ios/README.md`；合并时改 `Embodiment.md`、`Design.md`、`mindkit/README.md`、模块 README、手册模板。

验收（在主人的手机上、他那边的线上）：

1. 用免费账号装上；七天后按 README 重装一次，配对和信都还在。
2. 从 Mac App 扫码配对，一分钟内完成；密钥在钥匙串里，不在 `UserDefaults`。
3. 冷启动一秒内画出缓存里的她；五秒内连上（Tailscale 和公网入口两条路各试一次）；`digest` 没变时模块日志里没有发形象。
4. 她 `pb go @phone`：Mac 上演 `leave`、手机上演 `arrive`，话和表情跟过来；手机上打的字作为 `pet/text`、摸作为 `pet/touch` 到她那里；
   打开信，她收到一次 `pet/read`。
5. 手机锁屏 `settle_seconds` 以后，她收到的 `places` 里 `phone` 带 `pocket`，`here` 仍是 `phone`；这期间她说的话，
   他打开 App 时在“你没看的时候她说了”里一句不少；锁屏几分钟又打开，不叫醒她。
6. 她在 mac 时，手机上呼唤，她收到 `pet/call` `{"place": "phone"}`；送走要两步，她收到 `kernel/embodied`（`sent_off`）。
7. 五个开关默认都关；关着时她 `locate`、`see` 得到“主人没有允许”的 `error`；开着、App 在前台时得到 `location`、`sight`；
   App 在后台时 `see` 得到 `error`。用的时候头上的记号和 iOS 的指示都出现；「隐私」一页记下这一次。
8. 拍给她看一张照片，她收到 `sight`（`photo`，`by: owner`，带他附的那句话），能读到图。
9. 飞行模式开关、Wi-Fi 换蜂窝、进出地铁：网络回来 30 秒内连上；没有重复的 `read`；没送到的字标着“没送到”。
10. 后台不保持连接（Xcode 的能耗报告里后台没有持续的网络）；前台画面的 CPU 占用低（按形象的帧率重画）。

### 第 2 阶段：手表、小组件、快捷指令

- 手表 App（HTTP：glance 长轮询、act；WatchConnectivity 只同步设置）、触感、口述回复、呼唤、送走；表盘的复杂功能。
- iPhone 的小组件（主屏、锁屏，带“呼唤”按钮）；快捷指令“呼唤 Aki”“对 Aki 说……”。
- 每台设备一把钥匙（主人暂定放在这一阶段）。
- 可选：没有推送的实时活动（计时自己走，半小时后变灰）。

验收：

1. 抬腕打开手表 App，三秒内画出她（或空椅子和“在 mac 那边”），手机的 App 挂着、没开也一样。
2. 手表 App 在前台时，她 `pb go @phone`，手腕上一下 `.start`；她说话，一下 `.notification`，最后一句出现在她下面；
   她 `pb emit body tap '{}'`（开关开着），一下触感。
3. 手表上口述一句，她收到 `pet/text`；呼唤、送走、摸都到她那里。
4. 表盘上写着她在哪；她换了地方，手表 App 或 iPhone App 打开过一次以后表盘跟上。
5. 锁屏小组件显示她在哪；按“呼唤”，不打开 App，她收到 `pet/call`。快捷指令和 Siri 也一样。
6. 手表的位置设成 `watch` 时，`pb go @watch` 能去，手机上是空椅子和“在 watch 那边”。

### 第 3 阶段：付费账号、推送、实时活动

- APNs：揣着时她的话是一条加密的通知（Notification Service Extension 解开），她来了是一条安静的通知；镜像到手表；
  AirPods 上可以播报。
- 实时活动和灵动岛：她在手机这一处时开着，推送更新最后一句，她离开时推送结束它。
- TestFlight 分发。
- AirPods（见“AirPods”）：念她的话、点头摇头回答、在 App 里用 AirPods 的麦克风按住说话；“到了就念”和按柄说话看真机上
  能做到哪里。不要付费账号就能做的部分（念、点头摇头）可以提前到第 2 阶段之后做。

验收：

1. 手机锁着、手表 App 没开，她在 `phone` 说一句话，十秒内手机和手表上都有通知、手腕上一下；通知的内容在苹果那边是密文
   （抓包看推送的载荷）。
2. 她离开手机时，灵动岛里的她在十秒内淡出。
3. 用 TestFlight 装的构建，30 天后仍能打开。

## 合并时要改的

- `docs/Embodiment.md`：“不做的”里去掉手机、手表的原生前端；加“揣着”；手表默认和手机同一处的理由。
- `mindkit/README.md`：契约表里 `places` 的 `pocket`、`expires`，可选的 `locate`、`location`、`tap`，`see` 的 `facing`，
  `sight` 的 `photo`；目录里加 `core/`、`ios/`；把“（以后）phone/ watch/”改掉：它们是 pet 的位置，不是身体。
- `mindkit/pet/module/README.md`：上面“协议”一节的全部。
- `docs/Design.md`：`pet` 一节、设置（`pocket_seconds`）、“未指定与未实现”（HTTP 的三个请求、每台设备一把钥匙之前的密钥）。
- 手册模板（`body/CLAUDE.template.md`）的“身体”“桌宠”：揣着是什么、揣着时说的话要等他拿出手机、急事走通路；
  他的位置是关于他的事。Mindform 自己的 `CLAUDE.md` 她自己改。
- `docs/Roadmap.md` 第 4 阶段：iPhone / Apple Watch App 一项按阶段划掉。

## 待主人定的

2026-12-02、12-03 主人答了大部分；“暂定”的是先这样做、用下来再说。

1. **手表和手机是同一处**（`phone`）。**定了。** 理由见“身体还是位置”；把手表设成 `watch` 的门留着，默认不开。
2. **公网入口暂时不做，先用 Tailscale。** **定了。** 第 1 阶段只走 Tailscale 那条路；App 里两条路的设计不变，
   公网的入口以后再加。另开别的 VPN 时 Tailscale 不能同时开，这一点照旧要记着。
3. **`pocket_seconds` 十二小时。** **暂定**（Mindform 自己的建议）。手机在床头放一夜，她就在枕边一夜；早上他打开 Mac 看到的是
   “在 phone 那边”，要呼唤她过来。
4. **每台设备一把钥匙放在第 2 阶段。** **暂定。** 第 1 阶段照旧共用 `PET_KEY`。
5. **语音来的字标出来**：`text` 多一种 `application/json` 的 `{"text", "via": "voice"}`，她知道这句是听写的、可能听错。
   **暂定。** 第 1 阶段做“听”时一起改模块（`text` 收这种类型、原样交给她）。
6. **她的声音由她自己选**：`look/skin.json` 里可选的 `voice`（`{"lang", "name", "rate", "pitch"}`），face 找不到这个声音时
   用系统默认。**定了。** 模块不用改：形象的清单本来就原样带着它没有检查的键。
7. **“Aki 来你身边了”那条本地通知默认开**（可以关）。**定了。**
8. **没有推送的实时活动**要不要在第 2 阶段先做（她离开以后还显示半小时“上次知道她在你身边”）？**还没定。**
9. **位置只到区一级**：两位小数（约一公里）加区名（“东京都港区”），不到街道，也不只是城市。**暂定。**
   “到家了”“出门了”这种地理围栏不做，以后他想要再说。
10. **最低版本**：iOS 17、watchOS 10，不用为更老的系统做什么。**定了。**
11. **付费账号**什么时候买：第 1 阶段用下来觉得“揣着时听不到她”是主要的缺憾，就是该买的时候。**还没定。**

## 需要在真机上验证的

写的时候没有 Xcode、没有真机，下面这些是按文档和经验写的，第 1、2 阶段开始时先试：

- 免费账号能不能用 App Group、后台刷新（Background Modes）、交互小组件、App Intents 和 Siri 的快捷指令、实时活动；
  一台设备上免费签名的 App 个数上限把手表 App 和扩展算不算进去。
- iOS 进后台后连接多久断（预计几秒到 30 秒）；`BGAppRefreshTask` 在主人的用法下一天跑几次。
- 手表经 iPhone 转出去的 HTTP 走不走 iPhone 的 VPN；常亮显示时手表 App 的长轮询能不能跑、多久一次。
- `SFSpeechRecognizer` 中文能不能在设备上识别（不能时会送到苹果的服务器，要在开关旁边写明）。
- 公网入口到主人所在地的手机网络上的延迟和丢包；`URLSessionWebSocketTask` 在 20% 丢包下多久判断断线。
- Tailscale 的 `100.x` 地址会不会触发 iOS 的“本地网络”权限提示。
