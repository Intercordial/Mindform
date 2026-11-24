#!/usr/bin/env python3
"""A live test of the mail module against a real mailbox, in a loop back to itself. Not part of the unit tests.

    MAIL_PASSWORD=... live_mail.py --address A --imap-host H --smtp-host H

It runs the module, puts a hand-written message from the mailbox to itself into it over SMTP, and expects the
`mail` signal; then it asks the module to send a message to the same mailbox, and expects it to arrive there
without being delivered back. Both test messages are deleted at the end; nothing else in the mailbox is touched.
"""

import argparse
import asyncio
import imaplib
import json
import os
import smtplib
import subprocess
import sys
import tempfile
import time
import uuid
from email.message import EmailMessage
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LIB = REPO / "body" / "lib"
sys.path.insert(0, str(LIB))

from patchbay import Node, Port, jsonsig  # noqa: E402


async def main(args):
    password, tag = os.environ["MAIL_PASSWORD"], f"mindform-live-{uuid.uuid4().hex[:8]}"
    config = {"address": args.address, "imap_host": args.imap_host, "smtp_host": args.smtp_host, "poll_seconds": 5,
              "accept_from": [args.address], "allow_to": [args.address], "name": "Mindform live test"}  # fmt: skip
    data = tempfile.mkdtemp()
    proc = subprocess.Popen(
        [sys.executable, str(REPO / "body" / "modules" / "mail" / "node.py"), "--port", "19890", "--data", data, "--config", json.dumps(config)],
        env=dict(os.environ, PYTHONPATH=str(LIB)),
    )  # fmt: skip
    got = []
    node = Node("tester", inputs=[Port("sense", ["*/*"])])

    def on_hello(conn):
        if "send" not in conn.outputs:
            conn.describe(outputs=[Port(p.id, p.types) for p in conn.peer_inputs.values()])
        conn.patch_all("sense")

    node.on_hello = on_hello
    node.on_signal = lambda conn, input_id, signal, meta: got.append((meta["output"], signal.data))
    node.dial("ws://127.0.0.1:19890")

    async def until(condition, seconds, what):
        for _ in range(seconds * 2):
            if condition():
                return print(f"ok   {what}")
            await asyncio.sleep(0.5)
        raise SystemExit(f"FAIL {what}; got {got}")

    try:
        await until(lambda: Path(data, "state.json").exists(), 60, "the module logged in and noted where the mailbox ends")

        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = args.address, args.address, f"{tag} incoming"
        message.set_content("写给 Mindform 的一封测试信。")
        with smtplib.SMTP(args.smtp_host, 587, timeout=30) as server:
            server.starttls()
            server.login(args.address, password)
            server.send_message(message)
        await until(lambda: any(o == "mail" and d["subject"] == f"{tag} incoming" for o, d in got), 120, "a message that arrived came out of `mail`")
        arrived = next(d for o, d in got if o == "mail")
        assert arrived["sender"] == args.address.lower() and "测试信" in arrived["body"], arrived

        node.send("send", jsonsig({"to": "someone@example.org", "subject": f"{tag} refused", "body": "x"}))
        await until(lambda: any(o == "error" and "allow_to" in d["error"] for o, d in got), 20, "a recipient outside allow_to was refused")

        node.send("send", jsonsig({"to": args.address, "subject": f"{tag} outgoing", "body": "Mindform 发出的测试信。", "in_reply_to": arrived["message_id"]}))

        def in_mailbox():
            box = imaplib.IMAP4_SSL(args.imap_host, 993, timeout=30)
            box.login(args.address, password)
            box.select("INBOX")
            found = box.uid("search", None, "SUBJECT", f'"{tag} outgoing"')[1][0].split()
            box.logout()
            return bool(found)

        deadline = time.time() + 120
        while not await asyncio.to_thread(in_mailbox):
            if time.time() > deadline:
                raise SystemExit("FAIL the message the module sent did not arrive")
            await asyncio.sleep(5)
        print("ok   a message sent through `send` arrived in the mailbox")
        await asyncio.sleep(12)  # two polls: the module sees its own message and must not deliver it
        assert not any(o == "mail" and "outgoing" in d["subject"] for o, d in got), got
        print("ok   the module's own message was not delivered back")
    finally:
        proc.terminate()
        box = imaplib.IMAP4_SSL(args.imap_host, 993, timeout=30)
        box.login(args.address, password)
        for folder in ("INBOX", "Sent"):
            if box.select(folder)[0] != "OK":
                continue
            for uid in box.uid("search", None, "SUBJECT", f'"{tag}"')[1][0].split():
                box.uid("store", uid, "+FLAGS", "(\\Deleted)")
            box.expunge()
        box.logout()
        print("the test messages are deleted")
    os._exit(0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--address", required=True)
    parser.add_argument("--imap-host", required=True)
    parser.add_argument("--smtp-host", required=True)
    asyncio.run(main(parser.parse_args()))
