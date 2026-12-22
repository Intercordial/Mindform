#!/usr/bin/env python3
"""The mail module: a Patchbay node for one mailbox, over IMAP and SMTP.

    out mail    application/json   a message that arrived: {"sender", "from", "to", "subject", "date",
                                   "message_id", "in_reply_to", "headers", "body", "attachments"}
    in  send    application/json   a message to send: {"to", "subject", "body", "in_reply_to"?}
    in  act     application/json   do something to a delivered message: {"uid", "action", "folder"?}
                                   action: "trash" | "junk" | "archive" | "move" | "flag" | "unflag" | "seen" | "unseen"
    out error   application/json   a message that could not be sent or an action that failed: {"error", "request"}
    out done    application/json   an action that was carried out: {"uid", "action", "folder"?}
    out health  application/json   the mailbox cannot be checked (after 5 failures in a row), and again when it can
                                   (see lib/health.py)

Only mail that arrives after the first start is delivered. The password comes from the environment variable
named by `password_env` (default MAIL_PASSWORD). With `mark_seen = false` delivered mail stays unread, for a
mailbox that a person reads as well. One module can run several times, once per mailbox (see README). `accept_from` lists whose mail is delivered, `allow_to` where mail is sent: each entry is an
address, "@domain", or "*". Mail from anyone else stays unread in the mailbox.
"""

import argparse
import asyncio
import email
import email.policy
import email.utils
import html
import imaplib
import json
import logging
import os
import re
import smtplib
import time
from collections import deque
from email.message import EmailMessage
from pathlib import Path

import durable
import otlp
from health import PORT as HEALTH
from health import Health
from patchbay import Node, Port, jsonsig

log = logging.getLogger("mail")
BODY_LIMIT = 20000
# headers that say how far a message can be trusted and whether a machine sent it; passed on as they are
HEADERS = ("Authentication-Results", "Reply-To", "Cc", "Auto-Submitted", "Precedence", "List-Id")
# newsletters pad their preview line with characters nobody sees, in runs; one alone (in an emoji, in Persian) means something
UNSEEN = "\u00ad\u034f\u200b-\u200f\u2060\ufeff"
PADDING = re.compile(f"[{UNSEEN}][{UNSEEN} \\t\u00a0]{{4,}}")


def without_blanks(text):
    """`text` without the space that shows nothing: padding, spaces at the ends of lines, more than one empty line in a row."""
    lines = [line.rstrip() for line in re.split(r"\r\n|\r|\n", PADDING.sub(" ", text))]
    return "\n".join(line for i, line in enumerate(lines) if line or (i and lines[i - 1])).strip()


def plain_body(message):
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    text = part.get_content()
    if part.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(script|style).*?</\1>", "", text)
        text = html.unescape(re.sub(r"(?s)<[^>]+>", "", text))
    text = without_blanks(text)
    return text if len(text) <= BODY_LIMIT else text[:BODY_LIMIT] + f"\n… (cut; the whole body has {len(text)} characters)"



def quoted(folder):
    """A mailbox name as an IMAP argument: quoted, unless the server already gave it quoted."""
    folder = folder.strip()
    if len(folder) > 1 and folder.startswith('"') and folder.endswith('"'):
        return folder
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'

class Mail:
    def __init__(self, port, data, config):
        self.port, self.config = port, config
        self.address = config["address"]
        self.user = config.get("user", self.address)
        self.password = os.environ.get(config.get("password_env", "MAIL_PASSWORD"), "")
        self.mark_seen = config.get("mark_seen", True)
        self.state_path = Path(data) / "state.json"
        self.state = durable.load_json(self.state_path, {}, dict, log)[0]
        self.pending = deque()  # (uid, payload) fetched and not yet handed over
        self.fetched = 0
        self.node = Node(
            config.get("id", "mail"),
            inputs=[
                Port("send", ["application/json"], doc='{"to": "a@b" | [...], "subject", "body", "in_reply_to"?}'),
                Port("act", ["application/json"], doc='{"uid", "action": "trash"|"junk"|"archive"|"move"|"flag"|'
                     '"unflag"|"seen"|"unseen", "folder"?} on a message in INBOX'),
            ],
            outputs=[
                Port("mail", ["application/json"], doc=f"mail that arrived for {self.address}"),
                Port("error", ["application/json"], doc="mail that could not be sent, or an action that failed"),
                Port("done", ["application/json"], doc="an action that was carried out"),
                HEALTH,
            ],
        )
        self.health = Health(self.node)
        self.node.on_hello = lambda conn: conn.patch_same_name()
        self.node.on_signal = self.on_signal

    def on_signal(self, conn, input_id, signal, meta):
        handler = self.act if input_id == "act" else self.send
        asyncio.create_task(handler(signal.data))

    # -- receiving

    def fetch(self):
        """The messages that arrived since the last one seen, as [(uid, payload)]. Runs in a thread."""
        box = imaplib.IMAP4_SSL(self.config["imap_host"], int(self.config.get("imap_port", 993)), timeout=30)
        try:
            box.login(self.user, self.password)
            box.select("INBOX", readonly=not self.mark_seen)  # EXAMINE: nothing in the mailbox changes
            validity = int(box.response("UIDVALIDITY")[1][0])
            uid_next = int(box.status("INBOX", "(UIDNEXT)")[1][0].split()[-1].rstrip(b")"))
            if self.state.get("uidvalidity") != validity:
                self.state = {"uidvalidity": validity, "last_uid": uid_next - 1}
                self.save()
                return []
            last = max(self.state["last_uid"], self.fetched)
            if uid_next - 1 <= last:
                return []
            found = box.uid("search", None, f"UID {last + 1}:*")[1][0].split()
            messages = []
            for uid in sorted(int(u) for u in found if int(u) > last):
                raw = box.uid("fetch", str(uid), "(BODY.PEEK[])")[1][0][1]
                payload = self.payload(email.message_from_bytes(raw, policy=email.policy.default))
                if payload is not None:
                    payload["uid"] = uid
                if payload is not None and self.mark_seen:
                    box.uid("store", str(uid), "+FLAGS", "(\\Seen)")
                messages.append((uid, payload))
            return messages
        finally:
            try:
                box.logout()
            except Exception:
                pass

    def payload(self, message):
        sender = email.utils.parseaddr(str(message.get("From", "")))[1].lower()
        if sender == self.address.lower() and message.get("X-Mindform-Node") == self.node.id:
            return None  # our own mail, come back to us
        if not self.listed("accept_from", sender):
            log.info("left unread: mail from %s", sender)
            return None
        if self.config.get("accept_to"):
            # a mailbox shared by several minds: take only what is addressed to one of ours
            recipients = {a.lower() for _, a in email.utils.getaddresses(
                [str(v) for name in ("To", "Cc", "Delivered-To", "X-Original-To") for v in message.get_all(name, [])])}
            if not recipients & {a.lower() for a in self.config["accept_to"]}:
                log.info("left alone: mail to %s", ", ".join(sorted(recipients)) or "nobody visible")
                return None
        return {
            "mailbox": self.address,
            "sender": sender,
            "from": str(message.get("From", "")),
            "to": str(message.get("To", "")),
            "subject": str(message.get("Subject", "")),
            "date": str(message.get("Date", "")),
            "message_id": str(message.get("Message-ID", "")).strip(),
            "in_reply_to": str(message.get("In-Reply-To", "")).strip(),
            "headers": {name: " ".join(str(message[name]).split()) for name in HEADERS if message.get(name)},
            "body": plain_body(message),
            "attachments": [part.get_filename() or "(unnamed)" for part in message.iter_attachments()],
        }

    def save(self):
        durable.write_json(self.state_path, self.state, backup=True)

    async def poll(self):
        """Check the mailbox every poll_seconds. After failures, wait longer and longer: up to 30 minutes when the
        server answers and refuses (a server that refuses logins, QQ's risk control, Zoho's limits, only gets
        stricter when hammered), up to 5 minutes when it cannot be reached (the network is gone: a laptop on a
        train, a captive portal), so that mail is noticed soon after the network is back. The mind is told when the
        mailbox has failed five times in a row, and when it works again (`health`)."""
        period = float(self.config.get("poll_seconds", 30))
        failures = 0
        while True:
            unreachable = False
            try:
                for uid, payload in await asyncio.to_thread(self.fetch):
                    self.pending.append((uid, payload))
                    self.fetched = uid
                if failures:
                    log.info("checking the mailbox works again after %d failures", failures)
                failures = 0
                self.health.worked()
            except Exception as exc:
                failures += 1
                unreachable = isinstance(exc, OSError)  # no answer: DNS, a refused or reset connection, a timeout
                log.warning("checking the mailbox failed (%d in a row): %s", failures, exc)
                self.health.failed(f"{type(exc).__name__}: {exc}")
            cap = max(period, 300.0 if unreachable else 1800.0)
            await asyncio.sleep(min(period * 2 ** min(failures, 10), cap))

    async def deliver(self):
        """Hand over what arrived as soon as somebody subscribes to `mail`. A message counts as seen only then."""
        while True:
            while self.pending:
                uid, payload = self.pending[0]
                if payload is not None and not self.node.send("mail", jsonsig(payload, time=time.time())):
                    break
                self.pending.popleft()
                self.state["last_uid"] = uid
                self.save()
            self.health.flush()
            await asyncio.sleep(1)

    # -- acting on a message

    def special_folders(self, box):
        """{"trash": name, "junk": name, "archive": name} from the server's SPECIAL-USE flags and the settings."""
        found = {}
        for line in box.list()[1] or []:
            text = line.decode(errors="replace") if isinstance(line, bytes) else str(line)
            match = re.match(r'\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<name>.+)$', text)
            if not match:
                continue
            name = match["name"].strip()
            flags = match["flags"].lower()
            plain = name.strip('"').lower()
            for kind, flag, guesses in (("trash", "\\trash", ("trash", "deleted items", "deleted messages")),
                                        ("junk", "\\junk", ("spam", "junk", "junk e-mail")),
                                        ("archive", "\\archive", ("archive", "archives"))):
                if flag in flags or (kind not in found and plain in guesses):
                    found[kind] = name
        found.update(self.config.get("folders", {}))
        return found

    def do_act(self, request):
        uid = str(int(request["uid"]))
        action = request["action"]
        box = imaplib.IMAP4_SSL(self.config["imap_host"], int(self.config.get("imap_port", 993)), timeout=30)
        try:
            box.login(self.user, self.password)
            capabilities = box.capability()[1][0].decode().upper().split()  # the list before login can be shorter
            box.select("INBOX")
            flags = {"flag": ("+FLAGS", "(\\Flagged)"), "unflag": ("-FLAGS", "(\\Flagged)"),
                     "seen": ("+FLAGS", "(\\Seen)"), "unseen": ("-FLAGS", "(\\Seen)")}
            if action in flags:
                status, _ = box.uid("store", uid, *flags[action])
                if status != "OK":
                    raise RuntimeError(f"STORE failed for uid {uid}")
                return {"uid": int(uid), "action": action}
            if action == "move":
                folder = request["folder"]
            elif action in ("trash", "junk", "archive"):
                folder = self.special_folders(box).get(action)
                if not folder:
                    raise RuntimeError(f"no {action} folder found; set [folders] in the settings")
            else:
                raise ValueError(f"unknown action {action!r}")
            folder = quoted(folder)  # imaplib sends arguments as they are: "Deleted Items" must go quoted
            if not box.uid("search", None, f"UID {uid}")[1][0].split():
                raise LookupError(f"no message with uid {uid} in INBOX")
            if "MOVE" in capabilities:
                status, data = box.uid("move", uid, folder)
            elif "UIDPLUS" in capabilities:  # expunge only this message, never others marked deleted
                status, data = box.uid("copy", uid, folder)
                if status == "OK":
                    box.uid("store", uid, "+FLAGS", "(\\Deleted)")
                    box.uid("expunge", uid)
            else:
                raise RuntimeError("the server supports neither MOVE nor UIDPLUS")
            if status != "OK":
                raise RuntimeError(f"moving uid {uid} to {folder} failed: {data}")
            return {"uid": int(uid), "action": action, "folder": folder.strip('"')}
        finally:
            try:
                box.logout()
            except Exception:
                pass

    async def act(self, request):
        try:
            if self.config.get("readonly"):
                raise PermissionError(f"{self.address} is read-only")
            if not isinstance(request, dict) or "uid" not in request or "action" not in request:
                raise ValueError('a request is {"uid", "action", "folder"?}')
            result = await asyncio.to_thread(self.do_act, request)
            log.info("%s uid %s", result["action"], result["uid"])
            self.node.send("done", jsonsig(result))
        except Exception as exc:
            log.warning("action failed: %s", exc)
            self.node.send("error", jsonsig({"error": f"{type(exc).__name__}: {exc}", "request": request}))

    # -- sending

    def listed(self, setting, address):
        address = address.lower()
        for rule in self.config.get(setting, []):
            rule = rule.lower()
            if rule == "*" or rule == address or (rule.startswith("@") and address.endswith(rule)):
                return True
        return False

    def smtp(self, message, recipients):
        with smtplib.SMTP(self.config["smtp_host"], int(self.config.get("smtp_port", 587)), timeout=30) as server:
            server.starttls()
            server.login(self.config.get("smtp_user", self.user), self.password)
            server.send_message(message, to_addrs=recipients)

    async def send(self, request):
        try:
            if self.config.get("readonly"):
                raise PermissionError(f"{self.address} is read-only")
            if not isinstance(request, dict):
                raise ValueError("a request is a JSON object")
            to, cc = request.get("to"), request.get("cc")
            to = [to] if isinstance(to, str) else list(to or [])
            cc = [cc] if isinstance(cc, str) else list(cc or [])
            if not to or not all(isinstance(r, str) and "@" in r for r in to + cc):
                raise ValueError('"to" and "cc" are an address or a list of addresses')
            recipients = to + cc
            refused = [r for r in recipients if not self.listed("allow_to", r)]
            if refused:
                raise PermissionError(f"not in allow_to: {', '.join(refused)}")
            message = EmailMessage()
            message["From"] = email.utils.formataddr((self.config.get("name", ""), self.address))
            message["To"] = ", ".join(to)
            if cc:
                message["Cc"] = ", ".join(cc)
            message["Subject"] = str(request.get("subject", ""))
            message["Date"] = email.utils.formatdate(localtime=True)
            message["Message-ID"] = email.utils.make_msgid(domain=self.address.split("@")[-1])
            message["X-Mindform-Node"] = self.node.id
            if request.get("in_reply_to"):
                message["In-Reply-To"] = message["References"] = str(request["in_reply_to"])
            message.set_content(str(request.get("body", "")))
            await asyncio.to_thread(self.smtp, message, recipients)
            log.info("sent to %s: %s", recipients, message["Subject"])
        except Exception as exc:
            log.warning("sending failed: %s", exc)
            self.node.send("error", jsonsig({"error": f"{type(exc).__name__}: {exc}", "request": request}))

    async def run(self):
        await self.node.listen("127.0.0.1", self.port)
        await asyncio.gather(self.poll(), self.deliver())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data", required=True)
    parser.add_argument("--config", default="{}")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    otlp.attach("mail")  # its logs go to the owner's telemetry too, when the kernel has it on
    asyncio.run(Mail(args.port, args.data, json.loads(args.config)).run())
