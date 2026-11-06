# Mindform Interaction Graph

草案 1，2026-11-04。

## 1. 范围与约定

本规范以反应式图定义心智体中各部分之间的交互：图的节点、端口与边，边上流动的值，运行时对它们的保证，以及
节点接口 `mindform-graph/1`。节点怎样被构造、配置和接线成一张图，由构造层规定，不在本规范之内。

- 「必须」「不得」是硬性要求，「应当」是除非有明确理由否则照做，「可以」是允许。规范性条目带编号 `[IG-n]`。
- 类型用类 TypeScript 记法：`{ a: T, b?: T }` 中 `b` 可省略，省略不等于 `null`；`"x" | "y"` 是字面量联合；
  `T[]` 是列表；`{ [k: K]: V }` 是映射。消息和数据都是 JSON 对象，字段顺序无关。
- 字段注明了默认值的，省略等于给出默认值。§13 列出的配置项，未配置时取其默认值。

## 2. 图

- **[IG-1]** 一张图由节点和边组成。节点只通过边交互；边由运行时实现，节点之间没有其他通道。
- **[IG-2]** 节点的行为不在本规范之内。本规范只规定在节点的端口上可以观察到的：它收到哪些项和调用、以什么
  顺序收到，它发出的项和调用怎样被处理。
- **[IG-3]** 每张图都有一个保留名为 `kernel` 的节点，由运行时提供，不能被移除或替换。它发布状态流 `graph`
  （[IG-38]）；它的其他端口由构造层规定。

## 3. 值

### 3.1 基本类型

```
Name        = string   // [IG-4]
QName       = string   // "<节点名>.<端口名>"
Id          = string   // 1–128 个可打印 ASCII 字符，不透明
Origin      = string   // "<节点名>:<local>"，local 是 1–128 个可打印 ASCII 字符
Time        = number   // 运行时时钟的 Unix 时间，秒，UTC
Modality    = "text" | "json" | "binary"
MimeType    = string   // "type/subtype"，可带参数，如 "audio/pcm;rate=16000;channels=1;bits=16"
MimePattern = string   // MimeType，或 "type/*"
Interface   = { name: string, version: integer }
```

- **[IG-4]** Name 匹配 `^[a-z]([a-z0-9_]{0,62}[a-z0-9])?$`，并且不含 `__`。
- **[IG-5]** 接口名是一个或多个以点连接的 Name，`version ≥ 1` 是主版本，接口记作 `name@version`。两个接口相容，
  当且仅当名字相同且主版本相同。
- **[IG-6]** 规范 JSON 是按键排序、无多余空白、UTF-8、非 ASCII 字符不转义的序列化。两个值相同，当且仅当其
  规范 JSON 字节相同。
- **[IG-7]** MIME 类型比较时，类型和参数名不区分大小写，参数的顺序无关。`type/*` 匹配主类型为 `type` 的一切
  类型；不带参数的 `type/subtype` 匹配该类型带任何参数的形式；带参数的模式只匹配类型和参数都相同的类型。模式
  A 覆盖模式 B，当且仅当 B 匹配的类型 A 都匹配。

### 3.2 项

流上传送的值是项。

```
Item = {
  id: Id
  stream: QName            // 发布它的流
  kind: Name               // 流内的语义类型
  modality: Modality       // 等于流声明的模态
  payload: object          // §3.3
  origin?: Origin          // §3.4
  ts: Time                 // 被运行时接受的时刻
  at?: Time                // 事件发生的时刻
  provenance?: Id[]        // 所依据的项
}
```

- **[IG-8]** `id`、`ts` 和 `origin` 的最终值由运行时在接受时确定。`id` 在一张图的生命期内唯一。运行时接受项的
  先后构成一个全序，称为接受顺序。

### 3.3 载荷

```
text   : { text: string, [k: string]: any }
json   : { text?: string, [k: string]: any }
binary : { media_type: MimeType, data: string, text?: string, duration?: number }
```

- **[IG-9]** `binary` 的 `data` 是 base64，解码后不超过 8 MiB；`text` 是内容的文字替代；`duration` 是音视频的
  时长（秒）。连续的音频或视频是一串 binary 项，每项一帧或一块。`json` 载荷中的 `text` 是给人读的摘要。

### 3.4 来源

- **[IG-10]** 来源标明一个项出自谁。节点只能在自己的命名空间里声明来源：节点给出 `local`，运行时把来源定为
  `<节点名>:<local>`。
- **[IG-11]** 带 `provenance` 的项不得声明自己的来源。它可以继承 `provenance` 中某一项的来源，也可以没有来源。
- **[IG-12]** 运行时不解释来源，只把它随项传送，并在调用中作为原因的一部分交给被调用者（[IG-31]）。

## 4. 端口

节点有四种端口：发布流、输入、服务和调用口。同一节点的端口名两两不同。

### 4.1 流

```
StreamSpec = {
  name: Name
  kind: "event" | "state"                   // 默认 "event"
  modality: Modality                        // 默认 "text"
  types?: MimePattern[]                     // modality 为 "binary" 时必需，非空；否则不得出现
  overflow?: "drop_old:N" | "latest"        // 仅 event；N 为 1..100000；默认 "drop_old:200"
  attention?: "reply" | "notice" | "ambient"    // 仅 event；默认 "notice"
  stability?: "stable" | "semi" | "dynamic"     // 仅 state；默认 "dynamic"
  description: string
}
```

- **[IG-13]** 事件流是一串项。`attention` 描述它的项：`reply` 表示有一方在等待回答，`notice` 表示值得尽快
  注意，`ambient` 表示背景信息；它不要求消费者做出任何特定反应。
- **[IG-14]** 状态流在任一时刻的值是它最近发布的一项。`stable` 的状态只随节点的配置改变，`semi` 的状态随节点
  的状态改变，二者对同样的配置和状态给出同样的载荷字节；`dynamic` 无此约束。并非由心智体自己或节点的配置写出
  的文字，只能出现在 `dynamic` 状态中。名为 `instructions` 的流是使用说明，必须是 `stable` 的状态流；名为
  `state` 的流是当前状态，必须是 `dynamic` 的状态流。

### 4.2 输入

```
InputSpec = {
  name: Name
  accepts: MimePattern[]    // 能接收的 binary 类型；text 和 json 项总是可接收
  reliable: boolean         // 默认 false
}
```

- **[IG-15]** 一个输入汇合所有连到它的流边，按接受顺序收到这些流上的项。`reliable` 的输入获得 [IG-28] 的投递
  保证。

### 4.3 服务与调用口

```
MethodSpec  = { name: Name, description: string, params: Schema, timeout: number }   // timeout 默认 30
ServiceSpec = { name: Name, iface: Interface, methods: MethodSpec[], concurrent: boolean }   // concurrent 默认 false
UseSpec     = { name: Name, iface: Interface }
```

- **[IG-16]** `params` 的顶层是 `{"type": "object", "properties": …, "required": […],
  "additionalProperties": false}`。检查只使用关键字 `type`、`properties`、`required`、`additionalProperties`、
  `items`、`enum`、`minimum`、`maximum`、`minLength`、`maxLength`、`minItems`、`maxItems`，其余关键字被忽略。
  `timeout` 取 1 到 600 秒。
- **[IG-17]** 接口 `actions@1` 的方法面向模型：`description` 是给模型读的说明；成功时的值是
  `{ content: string, data?: object }`，向模型呈现结果的调用者只应呈现 `content`，失败时的 `message`
  （[IG-34]）也是给模型读的。其他接口的方法与值由定义该接口的规范规定。

### 4.4 节点规格

```
NodeSpec = {
  name: Name
  streams: StreamSpec[]     // 按 name 排序
  inputs: InputSpec[]       // 按 name 排序
  services: ServiceSpec[]   // 按 name 排序，各自的 methods 按 name 排序
  uses: UseSpec[]           // 按 name 排序
}
```

- **[IG-18]** 节点规格不合 §3、§4 的，节点不能接入图。

## 5. 边与图

```
StreamEdge = { from: QName, to: QName }    // 流 → 输入
CallEdge   = { from: QName, to: QName }    // 调用口 → 服务
Graph      = { nodes: NodeSpec[], streams: StreamEdge[], calls: CallEdge[] }   // 各列表排序
```

- **[IG-19]** 一张图是良构的，当且仅当：节点名两两不同，且有 `kernel`；每条流边从某个节点的流连到另一个节点的
  输入；每条调用边从某个节点的调用口连到另一个节点的服务；没有重复的边；流为 binary 时，其 `types` 中每个模式
  都被目标输入的 `accepts` 中某一模式覆盖；调用边两端的接口相容。
- **[IG-20]** 不良构时，错误是下列之一，并指明涉及的节点或边：`duplicate_node`、`missing_kernel`、
  `unknown_port`、`wrong_port_kind`、`self_edge`、`duplicate_edge`、`type_mismatch`、`iface_mismatch`。
- **[IG-21]** 图可以有环。

## 6. 流边的语义

- **[IG-22]** 节点发出一项后，运行时依次：
  1. 校验：流是该节点声明的流，`modality` 与流一致，载荷合 §3.3，binary 载荷的 `media_type` 被流的 `types` 中
     某一模式匹配，来源合 [IG-10]、[IG-11]，`provenance` 中的 id 都已知；不合即违规，该项被丢弃并记入日志，
     连接不受影响；
  2. 分配 `id` 和 `ts`，确定 `origin`；
  3. 把该项交给每个有流边从该流连来的输入。
- **[IG-23]** 运行时为每个输入的每条来源流保留尚未发出的项，发布者不被阻塞。事件流按其 `overflow`：
  `drop_old:N` 保留最新的 N 项，挤出的计为丢弃；`latest` 保留最新的 1 项，挤出的计为合并。状态流只保留最新的
  1 项，挤出的不计。
- **[IG-24]** 某输入在某条事件流上发生丢弃或合并后，运行时在向它发出该流的下一项之前，发出
  `loss { input, stream, dropped, coalesced }`，报告自上次报告以来的计数。
- **[IG-25]** 每个输入收到的项按接受顺序排列，[IG-26] 的情形除外。
- **[IG-26]** 一条流边建立时，以及持有输入的节点重连时，若来源是状态流且已有值，运行时先把当前值发给该输入，
  再发其他项。
- **[IG-27]** 非 `reliable` 的输入不确认，项发出即算投递。
- **[IG-28]** 对 `reliable` 的输入，运行时发出而尚未确认的事件项至多 `window` 项，达到上限时新项按 [IG-23] 留在
  运行时一侧。节点以 `ack { input, upto }` 确认该输入上发出的、直到 `upto` 为止的全部项。节点重连后，运行时在
  [IG-26] 之后、新项之前，按原顺序重发未确认的事件项。节点应当按 `id` 去重。状态项不重发。
- **[IG-29]** 运行时至少记住最近 10000 项的 id 及其来源。

## 7. 调用边的语义

- **[IG-30]** 节点经调用口发出调用，指明目标节点、方法、参数和原因 `cause`（它收到过的项的 id，可以为空）。
  运行时依次检查，任一项不满足即以相应错误回复而不转交：有调用边从该调用口连到目标节点的一个服务
  （`no_route`）；该服务有此方法（`unknown_method`）；参数符合 `params`（`bad_args`）；`cause` 中每个 id 都曾
  交给调用者的某个输入（`bad_cause`）。
- **[IG-31]** 运行时把方法、参数、调用者的节点名、`cause` 和 `cause_origins` 交给服务。`cause_origins` 是
  `cause` 中各项来源去重后的排序列表，没有来源的项不计。
- **[IG-32]** `concurrent` 为假的服务按收到调用的顺序逐个处理，前一个有结果或超时后才转交下一个；`concurrent`
  为真的服务可以并发。
- **[IG-33]** 方法的 `timeout` 内无结果的，以 `timeout` 回复，迟到的结果被丢弃。
- **[IG-34]** 调用的结果是 `{ value: any }` 或 `{ error: { code, message: string } }`，`code` 是 `no_route`、
  `unknown_method`、`bad_args`、`bad_cause`、`timeout`、`failed`（服务报告失败）、`unavailable`（服务的节点
  不在或故障）之一。
- **[IG-35]** 不能在 `timeout` 内完成的工作，方法先返回已开始，完成时由服务的节点在自己的流上发布项。

## 8. 图的变化

- **[IG-36]** 运行时以一张良构的新图整体替换当前的图。新节点在完成握手（[IG-44]）之后才接入边；替换在两次投递
  之间发生，任何节点都不会看到新旧图混合的状态。替换失败时，当前的图不变。
- **[IG-37]** 被移除的流边上尚未发出的项被丢弃，不报告。经被移除的调用边的新调用以 `no_route` 回复；转交给被
  移除节点、尚无结果的调用以 `unavailable` 回复。
- **[IG-38]** `kernel.graph` 是 `stable` 的状态流，其值的载荷是 `{ graph: Graph }`，即当前的图。每次替换之后
  运行时发布新值。

## 9. 时间

- **[IG-39]** 本规范中的一切 `Time` 都取自运行时的时钟。进程外节点以收到的最近一条运行时消息的 `now` 为当前
  时刻。

## 10. 节点接口 `mindform-graph/1`

### 10.1 信封

```
Request      = { type: string, id: integer, ... }
Reply        = { type: "reply", re: integer, ok: true, ... }
             | { type: "reply", re: integer, ok: false, code: "bad_request" | "unknown_type" | "not_ready", error: string }
Notification = { type: string, ... }
```

- **[IG-40]** 请求的 `id` 由发送方在一条连接内从 1 递增分配，每个请求恰有一个回复。运行时发出的每条消息带
  `now: Time`。
- **[IG-41]** `ok: false` 只表示协议错误：字段缺失或类型不符为 `bad_request`，不认识的请求为 `unknown_type`，
  握手完成前的请求为 `not_ready`。调用的成败在 `ok: true` 的回复中以 `result` 表示（[IG-34]）。
- **[IG-42]** 接收方忽略不认识的字段和不认识的通知。

### 10.2 运行时到节点

| type | 种类 | 字段 | 回复 |
|---|---|---|---|
| `hello` | 请求 | `protocol: "mindform-graph/1"`, `node: Name`, `config: object`, `state_dir: string` | `spec: NodeSpec` |
| `item` | 通知 | `input: Name`, `item: Item` | — |
| `loss` | 通知 | `input: Name`, `stream: QName`, `dropped: integer`, `coalesced: integer` | — |
| `call` | 请求 | `service: Name`, `method: Name`, `args: object`, `caller: Name`, `cause: Id[]`, `cause_origins: Origin[]` | `result` |
| `stop` | 请求 | `reason: string` | — |

### 10.3 节点到运行时

| type | 种类 | 字段 | 回复 |
|---|---|---|---|
| `emit` | 通知 | `stream: Name`, `kind: Name`, `modality: Modality`, `payload: object`, `origin?: string`, `inherit?: Id`, `at?: Time`, `provenance?: Id[]` | — |
| `call` | 请求 | `use: Name`, `target: Name`, `method: Name`, `args: object`, `cause: Id[]` | `result` |
| `ack` | 通知 | `input: Name`, `upto: Id` | — |
| `log` | 通知 | `level: "debug" \| "info" \| "warning" \| "error"`, `text: string` | — |

- **[IG-43]** `emit` 的 `origin` 是来源的 local 部分；`inherit` 指明继承来源的那一项，必须在 `provenance` 中；
  二者至多给出一个，带 `provenance` 时不得给 `origin`。
- **[IG-44]** 运行时发出的第一条消息是 `hello`；`hello` 的回复之前双方不发其他消息。`config` 的内容由构造层
  规定。节点不支持 `protocol` 所给版本时以 `bad_request` 回复。回复中的 `spec.name` 必须等于 `node`。

## 11. 传输

- **[IG-45]** 标准输入输出：每条消息一行 UTF-8 JSON，以 `\n` 结尾，不超过 16 MiB；父进程是运行时；子进程的
  标准错误是日志。WebSocket：每条消息一个文本帧，不超过 16 MiB；握手时双方校验身份并拒绝浏览器 Origin。同一
  进程内的实现可以用直接调用代替消息，语义不变。
- **[IG-46]** 下列情形是对方故障：消息不是 JSON 对象；超过长度上限；`call` 以外的请求在 `reply_timeout` 内无
  回复。运行时以错误结束在途的请求，其中转交给该节点的调用以 `unavailable` 回复；然后重启子进程，或关闭
  WebSocket 连接等待重连，或重新构造进程内节点。一个节点的故障不使其他节点停止。

## 12. MCP 映射

- **[IG-47]** 一个调用口所连的 `actions@1` 服务可以作为 MCP 工具提供：工具名是 `<节点名>__<方法名>`，输入
  schema 是 `params`，成功时工具结果的文字是 `content`，失败时 `isError` 为真、文字是 `message`。每次工具调用
  即一次经该调用口的调用。
- **[IG-48]** 一个 MCP 服务器可以作为节点接入：它的工具构成一个 `actions@1` 服务；它的通知构成一条 `attention`
  为 `ambient`、模态为 `json` 的事件流 `changed`。

## 13. 配置项

| 配置项 | 默认 | 条目 |
|---|---|---|
| `window` | 1000 项 | [IG-28] |
| `reply_timeout` | 30 秒 | [IG-46] |
