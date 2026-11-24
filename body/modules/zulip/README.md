# zulip

The Zulip module. A Patchbay node for one Zulip account (a bot or a user), over the Zulip REST API.

| Port | Direction | Type | Content |
|---|---|---|---|
| `message` | output | `application/json` | A message that arrived: `{"sender", "sender_name", "kind", "channel", "topic", "to", "content", "id", "mentioned"}`. `kind` is `direct` or `channel`. |
| `send` | input | `application/json` | `{"to": "a@b", "content"}` for a direct message (`to` may be a list), or `{"channel", "topic", "content"}`. |
| `error` | output | `application/json` | A message that could not be sent: `{"error", "request"}`. |

Settings (`[modules.zulip]`): `port`, `site`, `email`, `deliver`, `secrets = ["ZULIP_API_KEY"]`.

`deliver` is `direct`, `direct+mentions` (default) or `all` (every message of the subscribed channels).
The account's own messages are never delivered.
