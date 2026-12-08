# zulip

The Zulip module. A Patchbay node for one Zulip account (a bot or a user), over the Zulip REST API.

| Port | Direction | Type | Content |
|---|---|---|---|
| `message` | output | `application/json` | A message that arrived: `{"sender", "sender_id", "sender_name", "kind", "channel", "topic", "to", "content", "id", "mentioned", "why"}`, and `"caught_up": true` when it came while no queue was followed (see below). `kind` is `direct` or `channel`. `why` says why it arrived: `direct`, `mention` (the account, a group it is in, or everyone was mentioned), `followed` (a topic the account follows) or `channel` (`deliver = "all"`). `sender` and `to` are addresses as the server shows them, which may be `userN@<host>` instead of real addresses; `sender_id` is the user ID. |
| `badge` | output, retained | `application/json` | The unread channel messages, as a phone's badge counts them: `{"count", "text"}`, `text` the one or two topics with the most of them, `Topic 5、Other 2` (none when `count` is 0). Sent a moment (`badge_seconds`, default 3) after the unread state changed, when it is not what was sent last, and after every registration. The kernel shows it in the environment line and starts no turn for it (see `docs/Design.md`, “红点”). |
| `unread` | input | `application/json` | `{}`: which topics have unread messages. Answered on the output `unread`. |
| `unread` | output | `application/json` | `{"count", "topics": [{"channel", "stream_id", "topic", "count", "senders", "first_id", "last_id"}]}`: the topics the badge counts, the one with the latest message first. `senders` are names, in the order they first wrote (taken from the newest 1000 unread messages). Nothing is marked as read. |
| `read` | input | `application/json` | `{"channel", "topic", "limit"?}`: read a topic. `channel` is a name or a `stream_id`; `limit` (default 30, at most 1000) is how many unread messages at most. Answered on the output `read`. |
| `read` | output | `application/json` | `{"channel", "stream_id", "topic", "messages": [{"id", "sender", "sender_id", "sender_name", "time", "content", "unread"}], "left_out"}`: the newest `limit` unread messages of the topic, after up to 3 read ones that came just before them (`"unread": false`); with nothing unread, the topic's last 3 messages. `left_out` is how many older unread messages were not given (as far as the node's unread state tells; at least 1 when there are any); they stay unread and on the badge. A `read` gives the newest unread first, so a later one gives them only once nothing newer is unread; a larger `limit` gives them at once. Content is the plain text as written (Markdown), `time` ISO 8601 in the owner's time zone. The unread ones given are then marked as read (with `mark_read`), and the badge goes down. A message already handed over on `message` whose marking has not yet worked is given with `"unread": false`. |
| `send` | input | `application/json` | `{"to", "content"}` for a direct message: `to` is an address as the server shows it or a user ID, or a list of them. `{"channel", "topic", "content"}` for a channel. What the node sends is read by the account (the server leaves a message from a client of the API unread to its sender, unless asked). |
| `follow` | input | `application/json` | `{"channel", "topic"}` follows a topic; with `"follow": false` the account no longer follows it. |
| `error` | output | `application/json` | A request that failed (a message that could not be sent, a topic that could not be followed or read): `{"error", "request"}`. |
| `health` | output | `application/json` | The server cannot be reached: `{"ok": false, "since", "failures", "error"}` after 5 failures in a row; `{"ok": true, "since", "until", "failures"}` once it works again. Between them the module keeps trying, 10 seconds after a failure, doubled each time, up to 5 minutes. |

Settings (`[modules.zulip]`): `port`, `site`, `email`, `deliver`, `agents`, `mark_read`, `presence`, `badge`,
`badge_seconds`, `key_env`, `secrets = ["ZULIP_API_KEY"]`.

More accounts are more instances of the same module, each with its own `id`, `port` and key: `command = ["python3",
"modules/zulip/node.py"]`, `id = "zulip-work"`, `key_env = "ZULIP_WORK_API_KEY"`, `secrets = ["ZULIP_WORK_API_KEY"]`.
For a person's account (the owner's, watched on their behalf) set `presence = false` (do not show them online all
the time) and `mark_read = false` (leave their unread state as it is: neither what arrives nor what `read` gives is
marked as read); `badge = false` sends no badge.

## What wakes the mind, and what waits

A message on `message` wakes the mind. `deliver` chooses which:

- `direct`: direct messages.
- `direct+mentions` (default): direct messages and messages that mention the account.
- `conversations`: those, and every message of a topic the account follows. Zulip keeps the followed topics (in the
  web app: the topic's bell, or *Followed topics* in the left sidebar); the node reads them when it registers and
  hears of every change. The mind follows a topic itself, or stops, on `follow`; the module never follows or
  unfollows by itself. A followed topic that is quiet costs nothing.
- `all`: every message of the channels the account is subscribed to.

An unknown `deliver` stops the module, with the reason in its log.

The server can also follow topics for the account, as the account's settings say (*Personal settings ›
Notifications › Automatically follow topics*; `PATCH /api/v1/settings`): `automatically_follow_topics_policy` is
1 *participated* (sent a message, reacted with an emoji, voted in a poll), 2 *sent a message*, 3 *initiated* (Zulip's
default) or 4 *never*; `automatically_follow_topics_where_mentioned` (`true`: topics where the account is
mentioned; on by default). That is the account's business, not the module's, but with `conversations` it decides
what wakes the mind: by Zulip's defaults, a single mention makes the server follow the topic, and from then on every
message of it arrives, until the mind unfollows it. For a Mindform that follows only what it chooses (a topic where it
waits for an answer, unfollowed when the conversation is over), `4` and `false`:

    curl -u "$EMAIL:$ZULIP_API_KEY" -X PATCH "$SITE/api/v1/settings" \
        -d automatically_follow_topics_policy=4 -d automatically_follow_topics_where_mentioned=false

For one that should go on hearing every conversation it was asked into or took part in, without following by hand,
`2` and `true`.

`agents` lists other Mindforms (user IDs, or addresses as the server shows them): with `conversations` and `all`,
what they write in a channel arrives on `message` only when it mentions the account, so that two Mindforms in one
topic do not wake each other with every message. Their direct messages arrive.

The account's own messages are never delivered; they are recognised by the user ID of the account.

Everything else waits on the server, unread, as it would for a person with a phone: the node pushes nothing more
than the `badge`, and the mind looks when it wants to, with `unread` and `read`. Every message handed over on
`message` is marked as read (`mark_read`, default `true`), so the server's unread state, and the badge, are what the
mind has not been given; the server also does not send a delivered message again by email as a missed one. When
marking fails (the server cannot be reached), it is tried again a second later, then after twice as long each time, up
to 5 minutes; meanwhile the badge does not count those messages, and `read` does not give them as unread again. What
the server refuses to mark three times in a row (a message deleted while no queue was followed) is given up, and
counts as unread again.

The badge counts the unread messages of the channels the account is subscribed to, except muted channels and muted
topics, but with the topics unmuted or followed in a muted channel: what a phone's badge would count, without
direct messages (they arrive anyway). The node takes the unread messages from the server when it registers and
follows every change: new messages, messages read anywhere (in another client too), marked as unread again, muted
or unmuted topics and channels, subscriptions, messages deleted or moved to another topic or channel. When an
account has more than 50,000 unread messages, the server tells only the newest of them, and the badge counts fewer.
The account's own messages are never unread to it, whatever the server has (another client of the API may have sent
them without asking them read): neither the badge, `unread` nor `read` counts them; `read` gives them as read.

## Presence, and the queue

While the node runs it reports the account as present once a minute.

The server forgets an event queue that nobody polls for about ten minutes: the computer slept, the network was gone,
the module was stopped. Whenever the node registers a queue (at its start, and after the server forgot the last
one) it takes the unread state anew, and it first fetches the messages that came after the last one it handed over,
as `deliver` chooses them (`GET /messages` narrowed to direct messages, mentions and the topics followed, or
everything), and hands them over with `"caught_up": true` (at most 500). A server before Zulip 9.0 cannot narrow to
the topics followed (`is:followed`); the node then fetches every message after that one and keeps those of the topics
followed. The badge told at registering leaves out what is being caught up. The ID of that message is kept in
`state.json` in the module's data directory. At the very first start nothing that came before is delivered.
