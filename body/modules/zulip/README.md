# zulip

The Zulip module. A Patchbay node for one Zulip account (a bot or a user), over the Zulip REST API.

| Port | Direction | Type | Content |
|---|---|---|---|
| `message` | output | `application/json` | A message that arrived: `{"sender", "sender_id", "sender_name", "kind", "channel", "topic", "to", "content", "id", "mentioned"}`, and `"caught_up": true` when it came while no queue was followed (see below). `kind` is `direct` or `channel`. `sender` and `to` are addresses as the server shows them, which may be `userN@<host>` instead of real addresses; `sender_id` is the user ID. |
| `send` | input | `application/json` | `{"to", "content"}` for a direct message: `to` is an address as the server shows it or a user ID, or a list of them. `{"channel", "topic", "content"}` for a channel. |
| `error` | output | `application/json` | A message that could not be sent: `{"error", "request"}`. |
| `health` | output | `application/json` | The server cannot be reached: `{"ok": false, "since", "failures", "error"}` after 5 failures in a row; `{"ok": true, "since", "until", "failures"}` once it works again. Between them the module keeps trying, 10 seconds after a failure, doubled each time, up to 5 minutes. |

Settings (`[modules.zulip]`): `port`, `site`, `email`, `deliver`, `mark_read`, `presence`, `key_env`, `secrets = ["ZULIP_API_KEY"]`.

More accounts are more instances of the same module, each with its own `id`, `port` and key: `command = ["python3",
"modules/zulip/node.py"]`, `id = "zulip-work"`, `key_env = "ZULIP_WORK_API_KEY"`, `secrets = ["ZULIP_WORK_API_KEY"]`.
For a person's account (the owner's, watched on their behalf) set `presence = false` (do not show them online all
the time) and `mark_read = false` (leave their unread state as it is).

`deliver` is `direct`, `direct+mentions` (default) or `all` (every message of the subscribed channels).
The account's own messages are never delivered; they are recognised by the user ID of the account.

While the node runs it reports the account as present once a minute, and it marks each delivered message as read
(`mark_read`, default `true`). The server therefore does not send a delivered message again by email as a missed
one.

The server forgets an event queue that nobody polls for about ten minutes: the computer slept, the network was gone,
the module was stopped. Whenever the node registers a queue (at its start, and after the server forgot the last
one) it first fetches the messages that came after the last one it handed over, as `deliver` chooses them
(`GET /messages` narrowed to direct messages and mentions, or everything), and hands them over with
`"caught_up": true` (at most 500). The ID of that message is kept in `state.json` in the module's data directory.
At the very first start nothing that came before is delivered.
