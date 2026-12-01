# zulip

The Zulip module. A Patchbay node for one Zulip account (a bot or a user), over the Zulip REST API.

| Port | Direction | Type | Content |
|---|---|---|---|
| `message` | output | `application/json` | A message that arrived: `{"sender", "sender_id", "sender_name", "kind", "channel", "topic", "to", "content", "id", "mentioned"}`. `kind` is `direct` or `channel`. `sender` and `to` are addresses as the server shows them, which may be `userN@<host>` instead of real addresses; `sender_id` is the user ID. |
| `send` | input | `application/json` | `{"to", "content"}` for a direct message: `to` is an address as the server shows it or a user ID, or a list of them. `{"channel", "topic", "content"}` for a channel. |
| `error` | output | `application/json` | A message that could not be sent: `{"error", "request"}`. |

Settings (`[modules.zulip]`): `port`, `site`, `email`, `deliver`, `mark_read`, `presence`, `key_env`, `secrets = ["ZULIP_API_KEY"]`.

More accounts are more instances of the same module, each with its own `id`, `port` and key: `command = ["python3",
"modules/zulip/node.py"]`, `id = "zulip-work"`, `key_env = "ZULIP_WORK_API_KEY"`, `secrets = ["ZULIP_WORK_API_KEY"]`.
For a person's account (the owner's, watched on their behalf) set `presence = false` (do not show them online all
the time) and `mark_read = false` (leave their unread state as it is).

`deliver` is `direct`, `direct+mentions` (default) or `all` (every message of the subscribed channels).
The account's own messages are never delivered; they are recognised by the user ID of the account.

While the node runs it reports the account as present once a minute, and it marks each delivered message as read
(`mark_read`, default `true`). The server therefore does not send a delivered message again by email as a missed
one. Messages that arrive while the node is not running are not delivered later.
