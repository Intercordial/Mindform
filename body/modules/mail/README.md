# mail

The mail module. A Patchbay node for one mailbox, over IMAP (TLS) and SMTP (STARTTLS).

| Port | Direction | Type | Content |
|---|---|---|---|
| `mail` | output | `application/json` | A message that arrived: `{"sender", "from", "to", "subject", "date", "message_id", "in_reply_to", "headers", "body", "attachments"}`. `sender` is the bare address of the `From` header; `attachments` lists file names. `headers` holds these headers when the message has them, unchanged: `Authentication-Results` (what the receiving server verified: SPF, DKIM, DMARC), `Reply-To`, `Cc`, `Auto-Submitted`, `Precedence`, `List-Id`. |
| `send` | input | `application/json` | A message to send: `{"to", "subject", "body", "in_reply_to"}`. `to` is an address or a list; `in_reply_to` is optional, the `message_id` of the message answered. |
| `error` | output | `application/json` | A message that could not be sent: `{"error", "request"}`. |

Only mail that arrives after the first start is delivered. The body is plain text, cut at 20000 characters.
Attachments are not downloaded. The node does not verify the sender: `From` can be forged, and
`Authentication-Results` says whether the receiving server found it genuine. A delivered message is marked as read
in the mailbox.

Settings (`[modules.mail]`): `port`, `address`, `user` (default: `address`), `name`, `imap_host`, `imap_port`
(993), `smtp_host`, `smtp_port` (587), `poll_seconds` (30), `accept_from`, `allow_to`,
`secrets = ["MAIL_PASSWORD"]`.

`accept_from` lists whose mail is delivered, and `allow_to` lists where the node sends. An entry is an address,
`"@domain"`, or `"*"`. Mail from anyone else stays unread in the mailbox; a message to anyone else is refused
with an `error` signal.
