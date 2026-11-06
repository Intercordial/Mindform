# Reactive Graph Signals

草案 1，2026-11-05。

## 1. 范围与约定

本规范定义一个运行中的反应式图向观察者报告自身结构与活动的信号接口 `graph-signals/1`。它不依赖任何反应式库，
也不依赖 Mindform：任何反应式图的实现都可以作为信号源。观察者据此呈现图的当前结构、数据流动、激活、延迟、
积压与丢失，并可以录制和回放。

- 「必须」「不得」是硬性要求，「应当」是除非有明确理由否则照做，「可以」是允许。规范性条目带编号 `[GS-n]`。
- 类型用类 TypeScript 记法：`{ a: T, b?: T }` 中 `b` 可省略；`"x" | "y"` 是字面量联合；`T[]` 是列表；
  `{ [k: K]: V }` 是映射。
- §8 列出的配置项，未配置时取其默认值。

## 2. 模型

- **[GS-1]** 被观察的图由元素和连接组成。元素是图中有身份的东西：节点、流、算子、缓冲、端口等；连接是两个元素
  之间有方向的数据通路或调用通路。元素可以有一个父元素，由此构成层级。
- **[GS-2]** 某一时刻存在的全部元素和连接，称为该时刻的一阶视图。图在运行中增删元素和连接，表现为一阶视图随
  时间的变化。本规范只报告一阶视图及其变化，以及发生在其上的活动。
- **[GS-3]** 信号源是发出信号的一个进程或作用域，有在观察者处唯一的 `source` 名。元素和连接的 `id` 在其信号源内
  唯一；全局标识是 `<source>/<id>`。连接的端点可以是其他信号源的元素，此时用全局标识。
- **[GS-4]** 信号只是报告。发出或不发出信号，不得改变被观察的图的行为：信号源不得因观察者而阻塞、等待或改变
  任何数据的投递。

## 3. 元素与连接

```
Element = { id: string, kind: string, label: string, parent?: string, attrs: object }
Link    = { id: string, from: string, to: string, kind: "data" | "call", attrs: object }
```

- **[GS-5]** `kind` 是元素的种类，取值应当是 `node`、`stream`、`operator`、`buffer`、`input`、`service`、`use`
  之一，也可以是其他小写名字。`label` 是给人看的名字：同一份程序构造出的同一个元素，在各次运行中应当有相同的
  `label`；`id` 不要求跨运行稳定。
- **[GS-6]** `attrs` 是静态属性，例如溢出策略、容量、MIME 类型、接口。它们不得包含数据的内容。
- **[GS-7]** 移除一个元素，同时移除它的全部后代元素，以及以它们为端点的全部连接。

## 4. 信号

每条信号是一个 JSON 对象：

```
Signal = { source: string, seq: integer, t: number, type: string, ... }
```

`seq` 在一个信号源的一次连接内从 0 起逐条加 1；`t` 是信号源时钟的 Unix 时间，秒。

### 4.1 结构

| type | 字段 | 含义 |
|---|---|---|
| `snapshot` | `elements: Element[]`, `links: Link[]` | 当前的一阶视图，取代此前的全部结构 |
| `element.add` | `element: Element` | 增加元素 |
| `element.remove` | `id: string` | 移除元素（[GS-7]） |
| `link.add` | `link: Link` | 增加连接 |
| `link.remove` | `id: string` | 移除连接 |
| `attrs` | `id: string`, `attrs: object` | 替换元素或连接的静态属性 |

- **[GS-8]** 信号源在一次连接中发出的第一条信号是 `snapshot`。此后结构的每次变化都以增量信号报告。
- **[GS-9]** 增量信号引用的父元素和端点，必须在此前已经出现且尚未移除；跨信号源的端点不受此限。

### 4.2 活动

| type | 字段 | 含义 |
|---|---|---|
| `flow` | `link: string`, `t0: number`, `items: integer`, `bytes: integer`, `dropped: integer`, `coalesced: integer` | 时间窗口 `[t0, t)` 内经过该连接的项数、字节数、丢弃数与合并数 |
| `depth` | `id: string`, `value: integer`, `capacity?: integer` | 元素或连接上的积压：尚未发出的项数，加上已发出而尚未被确认的项数 |
| `latency` | `id: string`, `t0: number`, `count: integer`, `sum: number`, `max: number` | 时间窗口内完成的传送或调用的个数、总时长与最长时长（秒） |
| `span.start` | `span: string`, `id: string`, `label: string`, `parent?: string`, `cause?: string[]` | 某元素上一段活动开始，例如一次调用、一个回合 |
| `span.end` | `span: string`, `status: "ok" \| "error"`, `error?: string` | 该活动结束 |
| `item` | `link: string`, `item: string`, `bytes: integer`, `summary?: string`, `provenance?: string[]` | 一个项经过该连接（仅采样时发出，[GS-13]） |

- **[GS-10]** `flow`、`depth`、`latency` 是聚合信号。信号源按 `window` 秒的时间窗口聚合，只为窗口内有变化的
  元素或连接发出。
- **[GS-11]** `span` 的标识在信号源内唯一。`parent` 是外层活动的 `span`，`cause` 是引起它的项的标识。一个活动
  的元素被移除时，它尚未结束的活动视为以 `error` 结束。
- **[GS-12]** 项的标识由被观察的系统决定，应当与该系统里项的标识一致，以便观察者沿 `provenance` 追溯。
- **[GS-13]** `item` 信号只在观察者为某些连接请求了采样时发出（[GS-17]），且不超过所请求的速率。

### 4.3 丢失

| type | 字段 | 含义 |
|---|---|---|
| `gap` | `count: integer` | 此前有 `count` 条信号未能发出 |

- **[GS-14]** 信号源为观察者保留至多 `queue` 条尚未发出的信号；超出时丢弃最旧的，并在恢复发送时先发 `gap`。
  被丢弃的信号中有结构信号时，信号源在 `gap` 之后发出新的 `snapshot`。
- **[GS-15]** 观察者从 `seq` 的缺口或 `gap` 得知信号丢失。

## 5. 内容

- **[GS-16]** 信号不得包含被观察数据的内容。`summary` 只在信号源被明确配置为允许时出现，且必须经过脱敏。

## 6. 观察者到信号源

| type | 字段 | 含义 |
|---|---|---|
| `sample` | `links: string[]`, `rate: number`, `until: number` | 请求为这些连接发出 `item` 信号，每条连接每秒至多 `rate` 条，直到时刻 `until` |

- **[GS-17]** 信号源可以不支持采样；支持时按 `sample` 发出 `item`，不支持时忽略。新的 `sample` 取代旧的。

## 7. 编码与传输

- **[GS-18]** 信号和控制消息都编码为 UTF-8 JSON 对象。录制文件是按发出顺序排列的信号，每行一条（JSON lines）；
  多个信号源的录制可以合并为一个文件，按 `t` 排序。
- **[GS-19]** 实时传输使用 WebSocket，每条消息一个文本帧。连接建立后，信号源先发
  `{ type: "hello", protocol: "graph-signals/1", source, label }`，再发 `snapshot`。观察者和信号源都可以发起
  连接；本地之外的连接必须校验身份，并拒绝浏览器 Origin。
- **[GS-20]** 接收方忽略不认识的字段和不认识的信号。
- **[GS-21]** 没有观察者连接时，信号源应当只付出每个事件一次判断的代价，不构造信号。

## 8. 配置项

| 配置项 | 默认 | 条目 |
|---|---|---|
| `window` | 0.1 秒 | [GS-10] |
| `queue` | 10000 条 | [GS-14] |

## 9. 交互图的映射

实现 `docs/design/InteractionGraph.md` 的运行时作为信号源时，必须按下列方式映射：

- **[GS-22]** 每个节点是 `kind` 为 `node` 的元素，`label` 是节点名；它的每个端口是其子元素，`kind` 分别为
  `stream`、`input`、`service`、`use`，`label` 是端口名，`attrs` 是端口规格。
- **[GS-23]** 每条流边是 `kind` 为 `data` 的连接，从流到输入；每条调用边是 `kind` 为 `call` 的连接，从调用口到
  服务。图的整体替换以增量结构信号报告。
- **[GS-24]** 流边上的投递、丢弃与合并报告为该连接的 `flow`；运行时为该输入保留的、来自该流的尚未发出的项数，
  加上可靠输入上来自该流的已发出而未确认的项数，报告为该连接的 `depth`，`capacity` 是溢出策略的容量；从接受到
  发出的时长报告为该连接的 `latency`。
- **[GS-25]** 每次调用是服务元素上的一段活动：`span.start` 的 `cause` 是调用的 `cause`，`span.end` 的 `status`
  按调用结果。项的标识是交互图中项的 `id`。

在节点内部用反应式库构造的元素，以该节点元素为祖先，由库作为同一信号源或另一信号源报告。
