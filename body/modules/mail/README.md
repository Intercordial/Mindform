# mail

The mail module. A Patchbay node for one mailbox, over IMAP (TLS) and SMTP (STARTTLS).

| Port | Direction | Type | Content |
|---|---|---|---|
| `mail` | output | `application/json` | A message that arrived: `{"sender", "from", "to", "subject", "date", "message_id", "in_reply_to", "headers", "body", "attachments"}`. `mailbox` is the address of this mailbox, `uid` the message's IMAP UID in INBOX (for `act`). `sender` is the bare address of the `From` header; `attachments` lists file names. `headers` holds these headers when the message has them, unchanged: `Authentication-Results` (what the receiving server verified: SPF, DKIM, DMARC), `Reply-To`, `Cc`, `Auto-Submitted`, `Precedence`, `List-Id`. |
| `send` | input | `application/json` | A message to send: `{"to", "cc", "subject", "body", "in_reply_to"}`. `to` is an address or a list, `cc` (optional) likewise; `in_reply_to` is optional, the `message_id` of the message answered. |
| `act` | input | `application/json` | Do something to a delivered message in INBOX: `{"uid", "action", "folder"?}`. `action` is `trash`, `junk`, `archive` (moved to the server's special folder, found by its SPECIAL-USE flag or name, or set in `folders`), `move` (to `folder`), `flag`, `unflag`, `seen`, `unseen`. Nothing is ever deleted for good. |
| `error` | output | `application/json` | A message that could not be sent, or an action that failed: `{"error", "request"}`. |
| `health` | output | `application/json` | The mailbox cannot be checked: `{"ok": false, "since", "failures", "error"}` after 5 failures in a row; `{"ok": true, "since", "until", "failures"}` once it works again. Between them the module keeps trying: every `poll_seconds`, doubled after each failure, up to 5 minutes while the server cannot be reached (no network) and up to 30 minutes while it refuses. |
| `done` | output | `application/json` | An action that was carried out: `{"uid", "action", "folder"?}`. |

Only mail that arrives after the first start is delivered. The body is plain text, without the runs of empty lines and
invisible padding of newsletters, cut at 20000 characters.
Attachments are not downloaded. The node does not verify the sender: `From` can be forged, and
`Authentication-Results` says whether the receiving server found it genuine. A delivered message is marked as read
in the mailbox, unless `mark_seen = false`.

Settings (`[modules.mail]`): `port`, `address`, `user` (default: `address`), `name`, `imap_host`, `imap_port`
(993), `smtp_host`, `smtp_port` (587), `poll_seconds` (30), `accept_from`, `allow_to`,
`secrets = ["MAIL_PASSWORD"]`, `password_env` (`MAIL_PASSWORD`), `mark_seen` (`true`; `false` also opens INBOX read-only when fetching), `readonly` (`false`; `true` refuses
`send` and `act`), `accept_to` (empty: everything; otherwise only mail whose To/Cc/Delivered-To/X-Original-To names one of these
addresses is delivered, the rest is left unread — for a mailbox several minds share through aliases), `smtp_user` (default: `user`, for servers that log in differently for sending), `folders`
(e.g. `{trash = "Trash", junk = "Spam"}`).

## Several mailboxes

The module can run once per mailbox. Give each its own section, port, node id and password:

    [modules.mail-work]
    enabled = true
    command = ["python3", "modules/mail/node.py"]
    id = "mail-work"
    port = 8714
    address = "someone@example.org"
    imap_host = "imap.example.org"
    smtp_host = "smtp.example.org"
    accept_from = ["*"]
    allow_to = []                 # this node may not send
    mark_seen = false             # a person reads this mailbox too
    password_env = "MAIL_WORK_PASSWORD"
    secrets = ["MAIL_WORK_PASSWORD"]

Its ports are then `mail-work/mail`, `mail-work/act` and so on.

`accept_from` lists whose mail is delivered, and `allow_to` lists where the node sends. An entry is an address,
`"@domain"`, or `"*"`. Mail from anyone else stays unread in the mailbox; a message to anyone else is refused
with an `error` signal.
