# gate

Gate 模块：Mindform 在 Nostr 上的私信。NIP-17（NIP-44 加密、NIP-59 礼物包装），经过几个中继；
消息内容是 eidopsyche MindGate 的 envelope v1，回执、邀请与 MindGate 互通。密码学全在 `lib/nostr.py`，只用标准库。

| 端口 | 方向 | 内容 |
|---|---|---|
| `send` | 输入 | `{"to": npub 或联系人的名字, "text", "ref"?: 回复的那条消息的 id}` |
| `contact` | 输入 | `{"add": npub, "name", "tier"?, "relays"?}`、`{"set": 谁, "name"?, "tier"?, "relays"?}`、`{"block": 谁}`、`{"remove": 谁}`、`{"list": true}` |
| `invite` | 输入 | `{"create": {"name"?, "tier"?, "uses"?, "days"?}}`、`{"redeem": 令牌, "name"?, "tier"?}`、`{"revoke": id 或它的开头}`、`{"list": true}` |
| `look` | 输入 | `{"from"?: npub}`：陌生人留下的消息全文 |
| `state` | 输入 | Mindform 节点的 `state`：安静的输出等它醒着时再给 |
| `message` | 输出 | 主人和朋友的消息（见下） |
| `digest` | 输出 | `{"messages": [...]}`：熟人的消息，攒着，Mindform 醒着时给，最迟 `digest_hours` 小时 |
| `strangers` | 输出 | `{"senders": [{"from", "messages", "first", "last", "preview", "delegation"?}], "count", "new"}`，至多每 `stranger_hours` 小时一次；对 `look` 是 `{"messages": [...]}` |
| `ack` | 输出 | `{"id", "to", "name", "text", "status", "relays"?, "error"?}`：`relayed`（✓ 中继收下）、`stored`（✓✓ 对方存下）、`failed` |
| `invite` | 输出 | `{"event": "created", "id", "token", "expires", "uses", "tier"}`、`redeemed`、`joined`（有人用了我们的邀请）、`refused`、`revoked`、`list` |
| `contacts` | 输出 | `{"contacts": [{"npub", "name", "tier", "relays", "owner"?}], "changed"?, "succeeded"?}` |
| `error` | 输出 | `{"error", "request"}` |

一条消息：`{"from": npub, "name", "tier", "type": "chat" | "command", "text", "id", "time", "received", "ref"?, "command"?,
"delegation"?, "succeeded"?, "to"?}`。`id` 是消息（rumor）的 ID，回复时作为 `ref`。`delegation` 是对方出示的主人证书：
有效时 `{"owner": npub, "scopes", "expires"}`，无效时 `{"error", "owner"?}`。`to` 只在消息寄给旧密钥时出现。

设置（`[modules.gate]`）：`port`、`relays`（读和发的中继）、`secrets = ["MINDFORM_NSEC", "MINDFORM_NSEC_PREVIOUS"]`；
可选 `digest_hours`（12）、`stranger_hours`（24）、`stranger_days`（陌生人的消息留多久，30）、`publish_timeout`（10 秒）。
密钥和证书由 boot 工具的 `mindform identity` 给出；主人的公钥取自 `[owner] npub`。

## 分级

| 来者 | 怎样 |
|---|---|
| `blocked` | 丢掉，不存、不回执。 |
| 陌生人（不是联系人） | 存下，不叫醒，不回执。至多每天一次在 Mindform 醒着时给一份名单（`strangers`）；`look` 看全文。加为联系人后，他们留下的消息按新的级别送达。 |
| `acquaintance` | 回执；攒进 `digest`，等 Mindform 因别的事醒着时给，最迟 `digest_hours` 小时后。 |
| `friend` | 回执，作为 `message` 立即送达。 |
| `master` | 主人（`[owner] npub`），或被设为 master 的联系人。立即送达，并且只有它的 `command` 会送达；别人的 `command` 丢掉。 |

出示了有效证书、证书的主人就是自己主人的 Mindform（兄弟姐妹），不是联系人也按 `friend` 对待。

“安静”的输出（`ack` 的 ✓ 和 ✓✓、`digest`、`strangers` 名单）在 Mindform 不醒着时等着，醒着时一起给：
它们不单独叫醒 Mindform。还没收到过 `state` 时什么都不等。发送失败（`failed`）立即给。

## 线上的格式

- 消息是 kind 14 的 rumor，封在 kind 13 的 seal 里，再包进 kind 1059 的礼物包装（一次性密钥，时间随机提前至多两天）。
  回复带 `["e", ref]`。
- 内容是 envelope v1：`{"v": 1, "type": "chat" | "command" | "ack", "text"?, "command"?, "ref"?, "client"}`，
  外加本模块的 `cert`（主人的委托证书，有效时附上）和 `succession`（换过密钥后附上旧密钥签的指向）。
  对方用普通 NIP-17 客户端、发来纯文本时，送达为 `chat`，之后发给它的也是纯文本。
- 收到 `chat` 后给联系人回一个 `ack`（`ref` 是消息的 ID）：这是 ✓✓。陌生人不回。
- 邀请令牌是 MindGate 的 `mindgate-invite://` 格式（签名的 JSON，base64url），兑换是寄给发出者的 kind 25001 rumor
  `{"v": 1, "invite_id", "redeemer_relay", "redeemer_label_hint"}`。两边互相认得。
- 去重：礼物包装的 ID 和 rumor 的 ID 都记着（最近两万个），同一条消息从几个中继来、或被重新包装，都只送达一次。
- 连上一个中继时，发布自己的证书、身份事件（吊销、换钥）和 kind 10050（读私信的中继）；中继要求 NIP-42 AUTH 时，
  以当前和上一个密钥认证。
- 验证对方的证书时，向连着的中继查主人对这个密钥的吊销，每个密钥至多一小时一次。

## 换钥

`mindform identity rotate` 之后，模块以新密钥发信，同时还读寄给旧密钥的信。新密钥的信带着证书和 `succession`：
对方若把旧密钥存为联系人，而且旧密钥出示过同一个主人的证书，就把联系人移到新密钥上（`contacts` 里的 `succeeded`），
级别和名字不变。

## 不做的

- 不查对方的 kind 10050：发给外人时，用自己的中继加上联系人记着的 `relays`。
- 文件消息（kind 15）、群聊（多个 `p`）、NIP-17 的自抄送不做。
- 一条消息的正文至多 40000 字节。
