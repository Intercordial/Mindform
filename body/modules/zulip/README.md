# zulip

The Zulip module. A Patchbay node for one Zulip account (a bot or a user), over the Zulip REST API.

| Port | Direction | Type | Content |
|---|---|---|---|
| `message` | output | `application/json` | A message that arrived: `{"sender", "sender_id", "sender_name", "kind", "channel", "topic", "to", "content", "id", "mentioned", "why"}`, and `"caught_up": true` when it came while no queue was followed (see below). `kind` is `direct` or `channel`. `why` says why it arrived: `direct`, `mention` (the account, a group it is in, or everyone was mentioned), `followed` (a topic the account follows) or `channel` (`deliver = "all"`). `sender` and `to` are addresses as the server shows them, which may be `userN@<host>` instead of real addresses; `sender_id` is the user ID. |
| `digest` | output | `application/json` | Quiet (`x-quiet`): the kernel gives it to the mind with its next turn and starts no turn for it. The channel messages that did not arrive on `message`, `digest_minutes` after the first of them: `{"from", "to", "topics": [{"channel", "stream_id", "topic", "count", "senders", "first_id", "last_id", "last"}]}`, a topic per entry in the order they began, `last` the first line of its latest message. Only with `deliver` `conversations` or `all`. |
| `send` | input | `application/json` | `{"to", "content"}` for a direct message: `to` is an address as the server shows it or a user ID, or a list of them. `{"channel", "topic", "content"}` for a channel. |
| `follow` | input | `application/json` | `{"channel", "topic"}` follows a topic; with `"follow": false` the account no longer follows it. |
| `error` | output | `application/json` | A request that failed (a message that could not be sent, a topic that could not be followed): `{"error", "request"}`. |
| `health` | output | `application/json` | The server cannot be reached: `{"ok": false, "since", "failures", "error"}` after 5 failures in a row; `{"ok": true, "since", "until", "failures"}` once it works again. Between them the module keeps trying, 10 seconds after a failure, doubled each time, up to 5 minutes. |

Settings (`[modules.zulip]`): `port`, `site`, `email`, `deliver`, `agents`, `digest_minutes`, `mark_read`, `presence`,
`key_env`, `secrets = ["ZULIP_API_KEY"]`.

More accounts are more instances of the same module, each with its own `id`, `port` and key: `command = ["python3",
"modules/zulip/node.py"]`, `id = "zulip-work"`, `key_env = "ZULIP_WORK_API_KEY"`, `secrets = ["ZULIP_WORK_API_KEY"]`.
For a person's account (the owner's, watched on their behalf) set `presence = false` (do not show them online all
the time) and `mark_read = false` (leave their unread state as it is).

`deliver` chooses what arrives on `message`:

- `direct`: direct messages.
- `direct+mentions` (default): direct messages and messages that mention the account.
- `conversations`: those, and every message of a topic the account follows. Zulip keeps the followed topics (in the
  web app: the topic's bell, or *Followed topics* in the left sidebar); the node reads them when it registers and
  hears of every change. The server follows topics for the account by itself, as the account's settings say
  (*Personal settings › Notifications › Automatically follow topics*; `PATCH /api/v1/settings`):
  `automatically_follow_topics_policy` 1 *Topics I participate in* (sending, reacting with an emoji, voting in a
  poll), 2 *Topics I send a message to*, 3 *Topics I start* (Zulip's default), 4 *Never*; and
  `automatically_follow_topics_where_mentioned` (`true`: topics where the account is mentioned). For a Mindform:
  `2` and `true`, so that a conversation it was asked into or took part in goes on reaching it without a mention:

      curl -u "$EMAIL:$ZULIP_API_KEY" -X PATCH "$SITE/api/v1/settings" \
          -d automatically_follow_topics_policy=2 -d automatically_follow_topics_where_mentioned=true

  The mind follows a topic itself, or stops, on `follow`. A followed topic that is quiet costs nothing.
- `all`: every message of the channels the account is subscribed to.

`agents` lists other Mindforms (user IDs, or addresses as the server shows them): with `conversations` and `all`,
what they write in a channel arrives on `message` only when it mentions the account, and is otherwise told in the
digest, so that two Mindforms in one topic do not wake each other with every message. Their direct messages arrive.

With `conversations` and `all`, the channel messages that do not arrive are told in a digest every `digest_minutes`
(default 30; `0`: no digest). The digest is quiet: it does not wake the mind, it waits for its next turn (at the
latest the next heartbeat). To read a topic it tells of, `GET /api/v1/messages` with the narrow
`[{"operator": "channel", "operand": <stream_id>}, {"operator": "topic", "operand": <topic>}]` and `anchor` its
`first_id`. A digest is kept in memory only: what was gathered when the module stops is not told, nor is what came
while no queue was followed (see below).

The account's own messages are never delivered; they are recognised by the user ID of the account.

While the node runs it reports the account as present once a minute, and it marks each delivered message as read
(`mark_read`, default `true`). The server therefore does not send a delivered message again by email as a missed
one.

The server forgets an event queue that nobody polls for about ten minutes: the computer slept, the network was gone,
the module was stopped. Whenever the node registers a queue (at its start, and after the server forgot the last
one) it first fetches the messages that came after the last one it handed over, as `deliver` chooses them
(`GET /messages` narrowed to direct messages, mentions and the topics followed, or everything), and hands them over with
`"caught_up": true` (at most 500). The ID of that message is kept in `state.json` in the module's data directory.
At the very first start nothing that came before is delivered.
