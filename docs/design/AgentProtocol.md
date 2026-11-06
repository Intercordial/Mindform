# Mindform Agent Protocol

草案 4，2026-11-04。

## 1. 范围与约定

本规范定义心智体中运行时、agent 与环境三方在边界上的数据类型、组合规则、运行时的保证、agent 接口
`mindform-agent/1` 与环境接口 `mindform-env/1`。

- 「必须」「不得」是硬性要求，「应当」是除非有明确理由否则照做，「可以」是允许。规范性条目带编号 `[AP-n]`。
- 类型用类 TypeScript 记法：`{ a: T, b?: T }` 中 `b` 可省略，省略不等于 `null`；`"x" | "y"` 是字面量联合；
  `T[]` 是列表；`{ [k: K]: V }` 是映射。消息和数据都是 JSON 对象，字段顺序无关。
- 字段注明了默认值的，省略等于给出默认值。§5.6 列出的配置项，未配置时取其默认值。

## 2. 模型

- **[AP-1]** 一个心智体由一个运行时、一个 agent 和零个或多个环境组成。
- **[AP-2]** 环境与 agent 之间没有直接通道。感知、动作、订阅投递和接口调用都经过运行时。
- **[AP-3]** 运行时不是组合的成员，不能被替换。它在组合中表现为保留名为 `kernel` 的伪成员：提供接口
  `mind@1`，声明一条流 `changed`（[AP-43]），没有动作和片段。绑定和订阅可以指向 `kernel`。
- **[AP-4]** 组合的成员只有环境。agent 不是组合成员。
- **[AP-5]** 对外界而言，agent 是一个从感知流到动作流的过程。本规范只规定它收到什么、以什么顺序收到、发出的
  动作如何被处理；它何时、以何种方式产生动作，不在本规范之内。

## 3. 类型

### 3.1 基本类型

```
Name        = string   // [AP-6]
QName       = string   // "<Name>.<Name>"：环境名加成员名
Id          = string   // 1–128 个可打印 ASCII 字符，不透明
Origin      = string   // "<Name>:<local>"，local 是 1–128 个可打印 ASCII 字符；[AP-12]
Time        = number   // 运行时时钟的 Unix 时间，秒，UTC
Modality    = "text" | "event" | "binary"
MimeType    = string   // "type/subtype"，可带参数，如 "audio/pcm;rate=16000;channels=1;bits=16"
MimePattern = string   // MimeType，或 "type/*"；[AP-11]
Interface   = { name: string, version: integer }
Requirement = { iface: Interface, optional: boolean }
```

- **[AP-6]** Name 匹配 `^[a-z]([a-z0-9_]{0,62}[a-z0-9])?$`，并且不含 `__`。
- **[AP-7]** 接口名是一个或多个以点连接的 Name。`version ≥ 1` 是主版本。接口记作 `name@version`。
- **[AP-8]** 规范 JSON 是按键排序、无多余空白、UTF-8、非 ASCII 字符不转义的序列化。两个值相同，当且仅当其
  规范 JSON 字节相同。

### 3.2 感知

```
Perception = {
  id: Id
  source: Name             // 环境名，或 "kernel"
  stream: Name
  kind: Name
  modality: Modality       // 等于流声明的模态
  payload: object          // §3.3
  origin?: Origin          // §3.4
  ts: Time                 // 到达运行时的时刻
  at?: Time                // 事件发生的时刻
  provenance?: Id[]        // 所依据的感知
}
```

- **[AP-9]** `id`、`ts` 和 `origin` 的最终值由运行时在接收时确定。
- **[AP-10]** 任一消费者收到的感知按到达运行时的顺序排列。

### 3.3 载荷

```
text   : { text: string, [k: string]: any }
event  : { text?: string, [k: string]: any }
binary : { media_type: MimeType, data: string, text?: string, duration?: number }
```

- **[AP-11]** `binary` 的 `data` 是 base64，解码后不超过 8 MiB；`text` 是内容的文字替代；`duration` 是音视频的
  时长（秒）。音频或视频的连续传送是一串 binary 感知，每条一帧或一块。没有二进制数据、只有文字的感知是
  `text`。MIME 类型比较时，类型和参数名不区分大小写，参数的顺序无关。模式与类型的匹配：`type/*` 匹配主类型为
  `type` 的一切类型；不带参数的 `type/subtype` 匹配该类型带任何参数的形式；带参数的模式只匹配类型和参数都相同
  的类型。模式 A 覆盖模式 B，当且仅当 B 匹配的类型 A 都匹配。

### 3.4 来源

- **[AP-12]** 来源标明一条感知出自谁。环境只能在自己的命名空间里声明来源：环境给出 `local`，运行时把来源定为
  `<环境名>:<local>`。
- **[AP-13]** 带 `provenance` 的感知不得声明自己的来源。它可以继承 `provenance` 中某一项的来源，也可以没有
  来源。
- **[AP-14]** 运行时不解释来源，只把它随感知投递，并作为动作原因的一部分交给环境（[AP-38]）。

### 3.5 流

```
StreamSpec = {
  name: Name
  modality: Modality                      // 默认 "text"
  types?: MimePattern[]                   // modality 为 "binary" 时必需，非空；否则不得出现
  overflow: "drop_old:N" | "latest"       // N 为 1..100000；默认 "drop_old:200"
  attention: "reply" | "notice" | "ambient"   // 默认 "notice"
  internal: boolean                       // 默认 false
  description: string
}
```

- **[AP-15]** `attention` 描述这条流的感知：`reply` 表示有一方在等待回答，`notice` 表示值得尽快注意，
  `ambient` 表示背景信息。它不要求 agent 做出任何特定反应。
- **[AP-16]** `internal` 流只投递给订阅它的环境，不投递给 agent。
- **[AP-17]** 溢出策略约束运行时为一个消费者保留的、尚未发出的感知：`drop_old:N` 保留最新的 N 条，挤出的计为
  丢弃；`latest` 保留最新的 1 条，挤出的计为合并。发布者不被阻塞。丢弃和合并都以 `loss` 报告给该消费者
  （[AP-34]）。

### 3.6 动作

```
ActionSpec   = { name: Name, description: string, params: Schema, timeout: number }   // timeout 默认 30
ActionResult = { content: string, is_error: boolean, data?: object }                  // is_error 默认 false
```

- **[AP-18]** `params` 的顶层是 `{"type": "object", "properties": …, "required": […],
  "additionalProperties": false}`。检查只使用关键字 `type`、`properties`、`required`、`additionalProperties`、
  `items`、`enum`、`minimum`、`maximum`、`minLength`、`maxLength`、`minItems`、`maxItems`，其余关键字被忽略。
  `timeout` 取 1 到 600 秒，越界的签名无效。
- **[AP-19]** `content` 交给 agent；`data` 只记入日志，不交给 agent。

### 3.7 片段

```
SegmentSpec = { name: Name, stability: "stable" | "semi" | "dynamic", description: string }
```

- **[AP-20]** `stable` 片段只随环境的配置改变；`semi` 片段随环境的状态改变；二者对同样的配置和状态给出同样
  的字节。`dynamic` 片段无此约束。并非由心智体自己或环境的配置写出的文字，只能出现在 `dynamic` 片段中。
- **[AP-21]** 名为 `instructions` 的片段是使用说明，必须为 `stable`；名为 `state` 的片段是当前状态，必须为
  `dynamic`。

### 3.8 环境签名

```
EnvSignature = {
  name: Name
  functor: string
  version: integer
  provides: Interface[]
  requires: Requirement[]
  actions: ActionSpec[]       // 按 name 排序
  streams: StreamSpec[]       // 按 name 排序
  segments: SegmentSpec[]     // 按 name 排序
  subscribes: QName[]         // 排序
  concurrent: boolean         // 默认 false
}
```

- **[AP-22]** 每个环境提供 `env@1`。`provides`、`requires`、`subscribes` 由函子决定，载于函子目录；`actions`、
  `streams`、`segments` 可以随实例配置变化。一个函子不得声明两个接口名相同的需求。

### 3.9 agent 能力

```
AgentSpec = {
  name: string
  version: string
  accepts: MimePattern[]   // 能接收的 binary 感知类型；text 和 event 感知总是可接收
}
```

- **[AP-23]** 运行时的 agent 目录把实现名映射到 AgentSpec。agent 在 `hello` 回复中给出的 AgentSpec 必须与
  目录中的相同，否则该 agent 启动失败。

### 3.10 形状

```
Shape   = { version: integer, envs: EnvView[] }    // version 从 1 起，每次变化加 1；envs 按 name 排序
EnvView = { name: Name, actions: ActionSpec[], streams: StreamSpec[], segments: SegmentSpec[] }
```

- **[AP-24]** 形状包含组合中的每个环境和伪成员 `kernel`。`EnvView.streams` 不含 `internal` 流。

## 4. 组合

```
Plan = { agent: { impl: string, config: object }, envs: Inst[] }
Inst = { name: Name, functor: string, binds: { [iface_name: string]: Name }, config: object }
```

- **[AP-25]** 每个需求绑定到 `binds` 中为它写明的成员，不按接口搜索。被绑定者必须以需求的主版本提供该接口。
  未写明的可选需求不绑定；未写明的必需需求、以及 `binds` 中没有对应需求的键，都是错误。实例名两两不同且
  不为 `kernel`。依赖图无环。接口 `kernel.events`、`kernel.services`、`context` 不得作为需求。绑定规则的
  形式化模型是 `docs/design/ModuleSystem.lean`。
- **[AP-26]** 订阅是依赖：`subscribes` 中每一项的环境名必须是组合成员或 `kernel`；被订阅者先于订阅者启动；
  订阅计入无环检查。
- **[AP-27]** 静态检查只读计划、函子目录和 agent 目录，不构造实例。错误是下列之一，并指明涉及的实例：
  `unknown_functor`、`unknown_agent`、`reserved_name`、`duplicate_name`、`unbound`、`unknown_param`、
  `no_such_member`、`wrong_provider`、`cycle`。
- **[AP-28]** 签名检查在环境启动并给出签名之后、加入形状之前进行。错误是下列之一：`bad_signature`（签名不合
  §3 或与目录不符）、`unknown_stream`（订阅了不存在的流）、`unsupported_type`（非 `internal` 的 binary 流的
  `types` 中有未被 `AgentSpec.accepts` 中任一模式覆盖的模式）。签名检查失败即环境启动失败。

## 5. 运行时的保证

### 5.1 接收

- **[AP-29]** 运行时收到 `emit` 后依次：
  1. 校验：流是该环境声明的流，`modality` 与流一致，载荷合 §3.3，binary 载荷的 `media_type` 被流的 `types`
     中某一模式匹配，来源合 [AP-12]、[AP-13]；不合即违规，消息被丢弃并记入日志，连接不受影响；
  2. 分配 `id` 和 `ts`，确定 `origin`；
  3. 投递给每个订阅该流的环境；流不是 `internal` 时投递给 agent（§5.2）。
- **[AP-30]** 运行时至少记住最近 10000 条感知的 id 及其来源；`provenance` 或 `cause` 中未知的 id 是违规。

### 5.2 投递

- **[AP-31]** 每条 `perceive` 消息携带一条感知。运行时按 [AP-10] 的顺序发出。
- **[AP-32]** 运行时向 agent 发出而 agent 尚未确认的感知至多 `window` 条；达到上限时，新感知按其流的溢出策略
  留在运行时一侧（[AP-17]）。agent 以 `ack { upto }` 确认本连接上发出的、直到 `upto` 为止的全部感知。agent
  重启或重连后，运行时先按原顺序重发此前未确认的感知，再发新感知；agent 应当按 `id` 去重。
- **[AP-33]** 订阅环境收到的感知不需确认，也不重发；其缓冲按 [AP-17] 处理。
- **[AP-34]** 某消费者在某条流上发生丢弃或合并后，运行时在向它发出该流的下一条感知之前，发出
  `loss { stream, dropped, coalesced }`，报告自上次报告以来的计数。

### 5.3 动作

- **[AP-35]** 运行时收到 `act` 后依次检查，任一项不满足即回复错误结果而不派发：动作是当前组合中某个环境的
  动作；`args` 符合 `params`；`cause` 中每个 id 都曾投递给该 agent。
- **[AP-36]** `cause` 列出引起该动作的感知，可以为空。
- **[AP-37]** 对 `concurrent` 为假的环境，动作按收到的顺序逐个派发，前一个有结果或超时后才派发下一个；对
  `concurrent` 为真的环境可以并发；不同环境之间并发。`timeout` 内无结果的，回复错误结果 `timed out`，迟到的
  结果被丢弃。
- **[AP-38]** 运行时把动作名、`args`、`cause` 和 `cause_origins` 交给环境。`cause_origins` 是 `cause` 中各项
  来源去重后的排序列表，没有来源的项不计。
- **[AP-39]** 动作的一切失败，包括 [AP-35] 的拒绝、超时、环境报错和环境故障，都以 `ok: true` 且
  `result.is_error` 为真的回复返回。
- **[AP-40]** 不能在 `timeout` 内完成的工作，动作先返回已开始，完成时由环境在自己的流上推送感知。

### 5.4 组合变化

- **[AP-41]** 组合的变化先经静态检查，环境的增加或替换须通过签名检查。任一步失败，组合与变化前相同；同一
  变化在出现新的变化之前不重试。
- **[AP-42]** 变化应用后，组合中不再有的动作对 `act` 一律回复错误结果。
- **[AP-43]** 每次应用变化后，运行时发出新的 `shape`，并在 `kernel.changed` 上产生一条 `payload.text` 说明变化
  的感知。运行时产生的感知以 `kernel` 为 `source`，没有来源。
- **[AP-44]** 更换 agent 或其配置时，运行时向旧 agent 发 `stop`，再向新 agent 发 `hello`；新 agent 启动失败时
  以原设定重启旧 agent。未确认的感知按 [AP-32] 发给接任的 agent。

### 5.5 时间

- **[AP-45]** 协议中的一切 `Time` 都取自运行时的时钟。进程外成员以收到的最近一条运行时消息的 `now` 为当前
  时刻。

### 5.6 配置项

| 配置项 | 默认 | 条目 |
|---|---|---|
| `window` | 1000 条 | [AP-32] |
| `reply_timeout` | 30 秒 | [AP-56] |

## 6. agent 接口 `mindform-agent/1`

### 6.1 信封

```
Request      = { type: string, id: integer, ... }
Reply        = { type: "reply", re: integer, ok: true, ... }
             | { type: "reply", re: integer, ok: false, code: "bad_request" | "unknown_type" | "not_ready", error: string }
Notification = { type: string, ... }
```

- **[AP-46]** 请求的 `id` 由发送方在一条连接内从 1 递增分配，每个请求恰有一个回复。运行时发出的每条消息带
  `now: Time`。
- **[AP-47]** `ok: false` 只表示协议错误：字段缺失或类型不符为 `bad_request`，不认识的请求为 `unknown_type`，
  握手完成前的请求为 `not_ready`。
- **[AP-48]** 接收方忽略不认识的字段和不认识的通知。
- **[AP-49]** 运行时发出的第一条消息是 `hello`。`hello` 的回复之前双方不发其他消息。此后运行时先发 `shape`，
  再按 [AP-32] 投递感知。

### 6.2 运行时到 agent

| type | 种类 | 字段 |
|---|---|---|
| `hello` | 请求 | `protocol: "mindform-agent/1"`, `mind: Name`, `config: object`, `state_dir: string`；回复 `spec: AgentSpec` |
| `shape` | 通知 | `shape: Shape` |
| `perceive` | 通知 | `perception: Perception` |
| `loss` | 通知 | `stream: QName`, `dropped: integer`, `coalesced: integer` |
| `hint` | 通知 | `source: Name`, `kind: Name`, `text: string` |
| `stop` | 请求 | `reason: string` |

### 6.3 agent 到运行时

| type | 种类 | 字段 | 回复 |
|---|---|---|---|
| `act` | 请求 | `action: QName`, `args: object`, `cause: Id[]` | `result: ActionResult` |
| `render` | 请求 | `segments: QName[]` | `texts: { [q: QName]: string \| null }` |
| `ack` | 通知 | `upto: Id` | — |
| `log` | 通知 | `level: "debug" \| "info" \| "warning" \| "error"`, `text: string` | — |

- **[AP-50]** `render` 返回调用时刻的片段内容，不存在的片段为 `null`。
- **[AP-51]** `hint` 转达环境的提示（[AP-54]），不要求 agent 做出任何反应。

## 7. 环境接口 `mindform-env/1`

信封、错误码和未知内容的处理同 §6.1。

### 7.1 运行时到环境

| type | 种类 | 字段 | 回复 |
|---|---|---|---|
| `start` | 请求 | `protocol: "mindform-env/1"`, `mind: Name`, `name: Name`, `config: object`, `binds: { [iface_name: string]: Name }`, `state_dir: string` | — |
| `signature` | 请求 | — | `signature: EnvSignature` |
| `render` | 请求 | `segment: Name` | `text: string \| null` |
| `act` | 请求 | `action: Name`, `args: object`, `cause: Id[]`, `cause_origins: Origin[]` | `result: ActionResult` |
| `call` | 请求 | `iface: string`, `method: string`, `args: object` | `value: any` |
| `perceive` | 通知 | `perception: Perception` | — |
| `loss` | 通知 | `stream: QName`, `dropped: integer`, `coalesced: integer` | — |
| `stop` | 请求 | — | — |

### 7.2 环境到运行时

| type | 种类 | 字段 |
|---|---|---|
| `emit` | 通知 | `stream: Name`, `kind: Name`, `modality: Modality`, `payload: object`, `origin?: string`, `inherit?: Id`, `at?: Time`, `provenance?: Id[]` |
| `call` | 请求 | `iface: string`, `method: string`, `args: object`；回复 `value: any` |
| `hint` | 通知 | `kind: Name`, `text: string` |

- **[AP-52]** 运行时依次发出 `start` 和 `signature`。`signature` 回复之前环境不发其他消息。不支持 `protocol`
  所给版本的环境以 `bad_request` 回复 `start`。
- **[AP-53]** `emit` 的 `origin` 是来源的 local 部分；`inherit` 指明继承来源的那一项，必须在 `provenance` 中；
  二者至多给出一个，带 `provenance` 时不得给 `origin`。
- **[AP-54]** 收到 `hint` 时，运行时向 agent 发出 `hint`，`source` 为该环境名，`kind` 和 `text` 不变。
- **[AP-55]** 环境的 `call` 只能调用其 `binds` 中某个绑定的接口的方法。运行时把调用交给被绑定的成员，进程外
  成员收到 `call` 请求，其回复原样转回；绑定到 `kernel` 的调用由运行时回答。接口的方法由定义该接口的规范
  规定。

## 8. 传输

- **[AP-56]** 标准输入输出：每条消息一行 UTF-8 JSON，以 `\n` 结尾，不超过 16 MiB；父进程是运行时；子进程的
  标准错误是日志。WebSocket：每条消息一个文本帧，不超过 16 MiB；握手时双方校验身份并拒绝浏览器 Origin。
  同一进程内的实现可以用直接调用代替消息，语义不变。下列情形是对方故障：消息不是 JSON 对象；超过长度上限；
  `act` 以外的请求在 `reply_timeout` 内无回复。
- **[AP-57]** 对方故障时，运行时以错误结束在途请求，`act` 按 [AP-39]；然后重启子进程，或关闭 WebSocket 连接
  等待重连，或重新构造进程内成员。一个成员的故障不使心智体停止。

## 9. MCP 映射

- **[AP-58]** 形状中的动作可以作为 MCP 工具提供：工具名 `<env>__<action>`，输入 schema 为 `params`，结果文字
  为 `content`，`isError` 为 `is_error`。每次工具调用即一次 `act`。
- **[AP-59]** MCP 服务器可以作为环境接入：每个工具是一个动作；服务器的通知是一条 `attention` 为 `ambient`、
  模态为 `event` 的流 `changed`。
