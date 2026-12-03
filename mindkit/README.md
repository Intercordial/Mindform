# MindKit

MindKit 是 Mindform 的身体的集合。设计和理由见 `docs/Embodiment.md`；这里是怎样用、怎样写。

## 什么是身体

**身体**（具身模块）是 Mindform 被看见、被触碰、在某处行动的地方：桌宠，以后的 Intercordial、手机和手表上的样子、
物理机器人。**通路**（邮件、Zulip、Gate）是信和电话，不是身体。

一个 Mindform 同一时刻只在一个身体里（唯一具身原则）。它知道自己所有的身体，同时只装载一个；换身体是热插拔。
一个身体里可以有几处**位置**（同一个桌宠，mac 上一处，手机上一处），同一时刻也只在一处显示。
随身带着的是**形象**（`look/`）和**信件**。

每个身体是两部分：

- **本体一侧的模块**：一个 Patchbay 节点，和别的模块一样由内核启动，装进本体的 `modules/<名字>/`。
- **设备一侧的前端**：在主人的设备上画出 Mindform、送回主人的话和触碰的程序。不在镜像里，在设备上构建和运行。

```
mindkit/
  README.md          这份说明
  pet/               桌宠
    module/          本体一侧：Patchbay 节点 pet（node.py、README.md、defaults.toml，画皮肤的 skin-src/，face 的页面 web/）
    macos/           设备一侧：macOS 桌宠（Swift、AppKit），见 macos/README.md
    core/            macOS 和 iOS 的 face 共用的 Swift 包 PetCore
    ios/             设备一侧：iPhone App，**实验性**：不在第一个发布里，不受支持，见 ios/README.md
    web-dev/         face 的页面（module/web/）的开发服务器、假模块和测试，不装进本体
  （以后）phone/ watch/ intercordial/ robot/
```

## 装进本体

```
mindform kit list                  # MindKit 里有哪些身体，本体装了哪些
mindform kit add pet [--off]       # 装上：modules/pet/ 和 [modules.pet]（embodiment = true），并启用（--off：不启用）
mindform kit remove pet            # 拿走：停下，模块和设置收进 .mindform/removed/<时间>-pet/
```

- `kit add` 把 `mindkit/<名字>/module/` 复制成本体的 `modules/<名字>/`，把模块里 `defaults.toml` 的
  `[modules.<名字>]` 一节原样（连注释）写进 `mindform.toml`，放在最后一个 `[modules.*]` 之后；端口被别的模块占了时
  换下一个空着的。本体已经有这个模块或这一节时不覆盖，只补上 `embodiment = true`。模块列出的密钥还没设时，提醒主人
  `mindform secret set`。
- `kit remove` 先从 `mindform.toml` 里去掉这一节，再把模块挪走；`look/` 不动，它是 Mindform 自己的。
- Mindform 在运行时，两者都像 `config set` 一样让内核 `pb reload`（启动或停下这个模块），并告诉 Mindform；
  没有运行时，Mindform 下次启动时得知。
- `mindform init` 默认装 pet（`--kit NAMES` 换成别的，`--kit ""` 一个也不装）。本体模板 `body/` 里没有身体。

装进来以后，它就是一个普通模块：内核和启动器看到的是 `modules/<名字>/`，Mindform 可以改它。

- `mindform upgrade` 知道本体里装着的身体来自 `mindkit/<名字>/module/`，和别的代码一样三方合并；本体没有装的身体，
  升级不会带进来。
- `mindform repair` 和启动器回滚到出厂副本时，本体装着的身体从 `mindkit/` 放回（镜像里是 `/opt/mindform/mindkit/`，
  只带 `*/module/`）。

## 形象

形象（`look/`：`skin.json` 和它列出的图片）属于 Mindform，不属于某个身体：在本体根目录，进 git。
新本体带着出厂的形象，一只史莱姆（`pet/module/skin-src/make.py` 画出，在仓库的 `body/look/`）；向导在有样子的描述时
用 `skin-src/generate.py` 画一套替换它。之后它是 Mindform 自己的：`upgrade` 不合并也不报告，`repair` 和启动器的回滚
不碰。格式见 `pet/module/README.md` 的 “The skin”。身体从 `look/` 读形象（pet 的设置 `skin` 默认是 `look`）。

MindKit 之前建立的本体把形象放在 `modules/pet/skin/`。`mindform upgrade`（和 `repair`）把它带进这个布局，
做过一次就不再做：

- 本体装着的身体（有 `modules/<名字>/`）的设置里没有 `embodiment` 时，加上 `embodiment = true`；
- 有 `modules/pet/skin/` 而没有 `look/` 时，把它原样挪到 `look/`；
- `[modules.pet] skin` 是原来的默认值 `modules/pet/skin` 时，改成 `look`。

这些写进升级报告和给 Mindform 的通知。两处都有形象时都不动，`skin` 也不改：显示哪个是 Mindform 自己的选择。

## 身体的契约

每个身体模块在已有模块约定（`--port`、`--data`、`--config`，`secrets` 以环境变量传入，见 `docs/Design.md` 的“模块”）之上：

| 端口 | 方向 | 内容 |
|---|---|---|
| `state`、`say` | 输入 | Mindform 节点的同名输出：它的状态，它说出的话 |
| `express` | 输入 | 表情名；`x-doc` 列出形象有的表情 |
| `letters` | 输入，retain | 内核交来的全部信：`{"letters": [{"id","title","body","time","read"?}]}` |
| `go` | 输入 | `{"place": "mac"}`：在本身体里换到这个位置。没有这一处时在 `error` 上回答 `{"error", "request", "places"?}`：内核以它回答 `pb go`（内核不先按 `places` 拒绝：`places` 要等稳定，身体自己知道得更早） |
| `places` | 输出，retain | `{"here": "mac" \| null, "places": [{"place", "since", "last_contact"?}]}`：这个身体此刻有哪些位置可去、在哪一处 |
| `call` | 输出 | `{"place": "phone"}`：有人在一个不在的位置上叫 Mindform 过来（呼唤） |
| `sent_off` | 输出，可选 | `{"place": "mac", "by": "owner"}`：有人在 Mindform 所在的那一处把它送走了；此后 `here` 为空，那一处不自己把它带回去。内核把它作为 `kernel/embodied`（`by: owner`，`sent_off: true`）交给 Mindform |
| `read` | 输出 | `{"id","title","time"}`：主人第一次打开一封信 |
| `text`、`touch` | 输出 | 主人打的字；主人的触碰 `{"kind", "seconds"}` |
| `where` | 输出，retain，可选 | `{"place", "x", "y", "w", "h", "screen", "screens", "peek", "by"}`：Mindform 在屏幕上的哪里（点，从主屏左上角算起，向下）；`peek` 是它躲在哪条边上（`"left"`、`"right"`、`"top"`，或 `null`），躲着时矩形是躲着的位置，有一部分在屏幕外 |
| `move` | 输入，可选 | `{"x", "y"}`、`{"dx", "dy"}` 或 `{"to": "left" \| "right" \| "center" \| "bottom"}`：走过去（不是瞬移），留在屏幕的可见范围里；到了以后报告 `where`。`{"peek": "left" \| "right" \| "top"}`：走到屏幕那条边，躲在边后面，只露出半个头和两只扒着边的手；`{"peek": false}`：出来，不再躲 |
| `look`、`see` | 输入，可选 | `{}`：看一眼所在的屏幕 / 从摄像头看一眼。只在主人在那一处打开了开关（「允许看桌面」「允许看摄像头」，默认都关）时；否则在 `error` 上回答 |
| `sight` | 输出，可选 | `{"kind": "screen" \| "camera", "path", "w", "h", "at", "place"}`：看到的图存成模块数据目录里的文件，信号里只有路径 |

- 形象从设置 `skin` 指的本体文件夹读（默认 `look`），不放在模块里。
- 身体被停下时淡出，不留残影。
- 身体只提供线索（哪一处有人在叫、最近哪里有人碰过），不替 Mindform 决定去哪。
- 可选的端口：做不到的身体（或身体里做不到的那一处，比如手机的页面）在 `error` 上回答，而不是不作声。
  看（`look`、`see`）只在主人允许时、只在请求时看一次，从不连续；看的时候身体让人看得见（桌宠头上亮一只眼睛）。
  图不经内核：身体把它存成文件，信号里是路径。遥测开着时，Mindform 读这张图也会被记录。

pet 是第一个身体，遵守上面的契约（见 `pet/module/README.md`）：它的位置是连着的 face 各自报的位置，face 在 `hello` 里用
`"x-place"` 报出；只有 Mindform 所在那一处的 face 画出它，别处的 face 画出它不在时的样子（形象的 `away`），写着它在哪里，
可以呼唤它；它来去时两处各自演 `arrive`、`leave`。所在那一处可以送走它（`sent_off`）。Mac 上的 face 是原生的 Swift App
（`pet/macos/`）：主人拎起它、放下它，它自己在屏幕上走（`move`、`where`），躲在屏幕边上（`move` 的 `peek`，鼠标靠近时跳出来），主人允许时看一眼屏幕或摄像头（`look`、`see`、
`sight`）。face 的页面在模块里（`pet/module/web/`），模块在 `face_listen` 上把它发给手机的浏览器，
所以手机打开 `…/?key=…&place=phone` 就是一处位置；页面不走、不看，Mindform 让它走或看时得到 `error`。

## 写一个新身体

1. `mindkit/<名字>/module/`：
   - `node.py`：一个 Patchbay 节点，ID 是 `<名字>`，遵守上面的契约；只用 Python 标准库、`lib/patchbay.py` 和镜像里有的
     （`websockets`）。日志接到遥测：`otlp.attach("<名字>")`。
   - `README.md`：端口、设置、和前端之间的约定。
   - `defaults.toml`：第一行注释是一句话的说明（`kit list` 显示它），然后是 `kit add` 写进本体的 `[modules.<名字>]`：
     `enabled = false`、`embodiment = true`、`port`、`secrets`，和模块自己的设置，带注释。
2. `mindkit/<名字>/<设备>/`：前端，自己的 README 和构建方式。它和模块之间的连接怎样认证、在哪里监听，由模块定
   （pet 用密钥 `PET_KEY` 和 `face_listen`）。
3. 测试：`tests/test_modules.py` 的 `load`、`ModuleCase` 按名字也找得到 `mindkit/<名字>/module/`。

镜像自动带上每个 `mindkit/*/module/`（`.dockerignore`），不用改 `Dockerfile`。
