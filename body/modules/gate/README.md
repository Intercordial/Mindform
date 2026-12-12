# gate

Gate 模块：Mindform 在 Nostr 上的私信。NIP-17（NIP-44 加密、NIP-59 礼物包装），经过几个中继；
消息内容是 eidopsyche MindGate 的 envelope v1，回执、邀请与 MindGate 互通。密码学全在 `lib/nostr.py`，只用标准库。

| 端口 | 方向 | 内容 |
|---|---|---|
| `send` | 输入 | `{"to": npub 或联系人的名字, "text", "ref"?: 回复的那条消息的 id}` |
| `contact` | 输入 | `tier` 是 `friend`、`acquaintance`、`blocked`，不收 `master`。`{"add": npub, "name", "tier"?, "relays"?}`、`{"set": 谁, "name"?, "tier"?, "relays"?}`、`{"block": 谁}`、`{"remove": 谁}`、`{"list": true}` |
| `card` | 输入 | `{"make": {"level": "public" \| "acquaintance" \| "friend", "uses"?, "days"?, "name"?, "via"?}}`、`{"show": true}`：名片（见下） |
| `invite` | 输入 | `tier` 是 `friend`（默认）或 `acquaintance`。`{"create": {"name"?, "tier"?, "uses"?, "days"?, "via"?}}`、`{"redeem": 令牌, "name"?, "tier"?}`、`{"revoke": id 或它的开头}`、`{"list": true}` |
| `look` | 输入 | `{"from"?: npub}`：陌生人留下的消息全文 |
| `state` | 输入 | Mindform 节点的 `state`：安静的输出等它醒着时再给 |
| `message` | 输出 | 主人和朋友的消息（见下） |
| `digest` | 输出 | `{"messages": [...]}`：熟人的消息，攒着，Mindform 醒着时给，最迟 `digest_hours` 小时 |
| `strangers` | 输出 | `{"senders": [{"from", "messages", "first", "last", "preview", "delegation"?}], "count", "new"}`，至多每 `stranger_hours` 小时一次；对 `look` 是 `{"messages": [...]}` |
| `ack` | 输出 | `{"id", "to", "name", "text", "status", "relays"?, "error"?}`：`relayed`（✓ 中继收下）、`stored`（✓✓ 对方存下）、`failed` |
| `invite` | 输出 | `{"event": "created", "id", "token", "expires", "uses", "tier", "via"?, "link"?}`、`redeemed`、`joined`（有人在 Nostr 上用了我们的邀请：`from`、`name`、`tier`、`where`、`via`?）、`refused`（`reason`）、`revoked`、`list`（登记里的每一张：`tier`、`uses`、`used`、`expires`、`revoked`、`name`、`via`、`state`、`by`: `[{"who", "where": "nostr" \| "web", "time"}]`） |
| `card` | 输出 | `{"level", "link", "text", "svg", "qr", "invite"?: {"id", "token", "tier", "uses", "expires", "via"?}, "note"?}`；对 `show` 另有 `profile`、`delegation` |
| `contacts` | 输出 | `{"contacts": [{"npub", "name", "tier", "relays", "owner"?}], "changed"?, "succeeded"?}` |
| `error` | 输出 | `{"error", "request"}` |

一条消息：`{"from": npub, "name", "tier", "type": "chat" | "command", "text", "id", "time", "received", "ref"?, "command"?,
"delegation"?, "succeeded"?, "to"?}`。`id` 是消息（rumor）的 ID，回复时作为 `ref`。`delegation` 是对方出示的主人证书：
有效时 `{"owner": npub, "scopes", "expires"}`，无效时 `{"error", "owner"?}`。`to` 只在消息寄给旧密钥时出现。

设置（`[modules.gate]`）：`port`、`relays`（读和发的中继）、`secrets = ["MINDFORM_NSEC", "MINDFORM_NSEC_PREVIOUS"]`；
可选 `digest_hours`（12）、`stranger_hours`（24）、`stranger_days`（陌生人的消息留多久，30）、`publish_timeout`（10 秒）、
`about`（名片上的一句话）、`public_url`（覆盖 `[modules.pet] public_url`）。
密钥和证书由 boot 工具的 `mindform identity` 给出；主人的公钥取自 `[owner] npub`。

## 分级

| 来者 | 怎样 |
|---|---|
| `blocked` | 丢掉，不存、不回执。 |
| 陌生人（不是联系人） | 存下，不叫醒，不回执。至多每天一次在 Mindform 醒着时给一份名单（`strangers`）；`look` 看全文。加为联系人后，他们留下的消息按新的级别送达。 |
| `acquaintance` | 回执；攒进 `digest`，等 Mindform 因别的事醒着时给，最迟 `digest_hours` 小时后。 |
| `friend` | 回执，作为 `message` 立即送达。 |
| `master` | 主人（`[owner] npub`），或带着主人签名的授权的密钥（见下）。立即送达，并且只有它的 `command` 会送达；别人的 `command` 丢掉。 |

出示了有效证书、证书的主人就是自己主人的 Mindform（兄弟姐妹），不是联系人也按 `friend` 对待。

“安静”的输出（`ack` 的 ✓ 和 ✓✓、`digest`、`strangers` 名单）在 Mindform 不醒着时等着，醒着时一起给：
它们不单独叫醒 Mindform。还没收到过 `state` 时什么都不等。发送失败（`failed`）立即给。

## master 只由主人给

本模块的端口造不出 master：`contact` 的 `add`/`set`、`invite` 的 `create`/`redeem`、`card` 的 `level` 遇到 `master` 都报错。
一个密钥是 master，只有两种情形：它是 `[owner] npub`；或者 `.mindform/identity/masters/` 里有主人签名的授权
（kind 30571，绑定这个 Mindform 的密钥，有期限），而且没有被收回（kind 1572，或主人对那个密钥的吊销）。
这些文件由 boot 工具用主人的私钥写，主人的私钥不在本体里：

    mindform identity grant-master NPUB [--days 365]     # 这个密钥是 master
    mindform identity revoke-master NPUB|邀请的ID         # 不再是
    mindform identity invite-master [--days 7] [--name 名字]   # 一张 master 级的邀请（一次），打印令牌
    mindform identity show                                # 现在有哪些

模块每次判断级别时看这个文件夹，授予和收回不需要重启。联系人里存的级别永远不是 `master`；`contact list` 给的是算出来的级别。
master 级的邀请是 Mindform 的密钥签的普通令牌，外加主人签的、指着它的 ID 的授权：兑换时（只在 Nostr 上，一次）验授权当时有效，
之后每次判断仍要它没被收回。登记里一张没有主人授权的 `master` 邀请，兑换时被拒（`not the owner's`）。

从前（0.1.0 及以前）经端口设成 master 的联系人，读出来按 `friend` 对待，日志里说一次；主人用 `grant-master` 补回。
这防的是 Mindform 被人说动、经端口给出主人的权限，不防它改自己的文件。

## 名片

名片 = Mindform 自己签的 kind 0 + 主人的委托证书（kind 30570）。kind 0 的 `content`：

    {"name", "about", "picture": "<public_url>/avatar.png", "website": "<public_url>",
     "mindform": {"harness": "mindform/claude-code", "model", "owner": npub, "version", "picture_sha256"}}

谁拿到这两个事件，都能用标准的 Nostr 验签加上证书的检查（`lib/card.py` 的 `verify`）离线确认：是它本人，属于谁。
头像是 `look/` 里 `idle` 的第一帧（放大到 224 像素以内的整数倍）。模块启动时、之后每次 tick 时比较名片说的东西
（名字、头像、底层、模型、地址、主人、证书），变了才重签，发布到自己的中继，并写进 `.mindform/social/`：`card.json`
（`{"profile", "delegation", "npub", "relays"}`）和 `avatar.png`；pet 的页面 `/card`、`/card.json`、`/avatar.png` 从那里读。

- `{"make": {"level": "public"}}`：只说它是谁。`link` 是 `<public_url>/card`。
- `{"make": {"level": "acquaintance" | "friend", "uses"?: 1, "days"?: 7, "name"?}}`：另带一张那一级的邀请（至多 100 次、365 天）。
  `link` 是 `<public_url>/join#<令牌的短写>`，`invite.token` 是整张 `mindgate-invite://`（给 Nostr 客户端）。
- `"via": "朋友的名字"`：介绍卡，只能是相识级，默认 5 次：交给一位朋友，由他转给别人。凭它来的人带着 `via`
  （`joined`、联系人、pet 的客人、`invite list`）。
- `{"show": true}`：公开的那一张，另带 `profile`（kind 0）和 `delegation`。
- 回答里 `text` 是能贴进聊天的纯文本；`svg` 是名片（640×320，头像内嵌，二维码是 `link`），`qr` 是只有二维码的 PNG，
  都是 `.mindform/social/cards/` 下的文件路径。
- 没有 `public_url` 时名片没有网址：公开名片的 `link` 是 `nostr:<npub>`，邀请的 `link` 就是令牌，`note` 里说明。

## 邀请的登记

邀请只有一种令牌，本模块签。同一张可以在 Nostr 上兑换（成为联系人），也可以在 pet 的页面 `/join#…` 上兑换（成为桌宠的客人）；
次数、期限、收回在一处算：`.mindform/social/invites.json`（`lib/invites.py`，文件锁下改，pet 也读写它）。
登记不存签名，所以读到它的人手里没有邀请；`invite list` 就是它的内容，加上 `state`（`open`、`revoked`、`expired`、`used up`）。
pet 没有 Mindform 的私钥，只用公钥验签；没有启用本模块的 Mindform 发不了网页邀请。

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
- 连上一个中继时，发布自己的证书、身份事件（吊销、换钥）、名片的 kind 0 和 kind 10050（读私信的中继）；中继要求 NIP-42 AUTH 时，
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
