#!/usr/bin/env python3
"""The Zulip module: a Patchbay node for one Zulip account, over the Zulip REST API.

    out message   application/json   a message that arrived: {"sender", "sender_id", "sender_name",
                                     "kind": direct|channel, "channel", "topic", "to", "content", "id", "mentioned"}
    in  send      application/json   {"to": address or user ID, or a list, "content"}  or  {"channel", "topic", "content"}
    out error     application/json   a message that could not be sent: {"error", "request"}
    out health    application/json   the server cannot be reached (after 5 failures in a row), and again when it can
                                     (see lib/health.py)

`deliver` chooses what arrives: "direct" (direct messages), "direct+mentions" (the default) or "all" (also every
message of the channels the account is subscribed to). The API key comes from the environment variable named by
`key_env` (default ZULIP_API_KEY), so that several instances can watch several accounts.

While it runs, the node reports the account as present, and it marks each message it hands over as read: the
server then does not also send the message by email as one that was missed.

The server forgets an event queue that nobody polls for about ten minutes (a laptop that slept, a network that was
gone, the module stopped). Whenever the node registers a queue, it first fetches what arrived since the last
message it handed over (`state.json` in the data directory keeps its ID), with the same choice of what arrives, and
hands those over marked `"caught_up": true`. At the very first start nothing before it is delivered.
"""

import argparse
import asyncio
import base64
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from pathlib import Path

import durable
import otlp
from health import PORT as HEALTH
from health import Health
from patchbay import Node, Port, jsonsig

log = logging.getLogger("zulip")
CATCH_UP = 500  # messages fetched at most after a lost queue
RETRY = (10, 300)  # seconds before listening again after a failure: the first, and at most


class Zulip:
    def __init__(self, port, data, config):
        self.port, self.config = port, config
        self.site = config["site"].rstrip("/")
        self.email = config["email"]
        token = base64.b64encode(f"{self.email}:{os.environ.get(config.get('key_env', 'ZULIP_API_KEY'), '')}".encode()).decode()
        self.auth = f"Basic {token}"
        self.deliver_what = config.get("deliver", "direct+mentions")
        self.pending = deque(maxlen=1000)
        self.user_id = None
        self.delivered = []  # IDs of messages handed over and not yet marked as read
        self.state_path = Path(data) / "state.json"
        self.last_id = durable.load_json(self.state_path, {}, dict, log)[0].get("last_id")  # the last message handed over
        self.taken = self.last_id or 0  # the highest message ID taken in, handed over or not
        self.node = Node(
            config.get("id", "zulip"),
            inputs=[
                Port(
                    "send",
                    ["application/json"],
                    doc='{"to": "a@b" | [...], "content"} | {"channel", "topic", "content"}',
                )
            ],
            outputs=[
                Port("message", ["application/json"], doc=f"Zulip messages for {self.email} at {self.site}"),
                Port("error", ["application/json"], doc="a message that could not be sent"),
                HEALTH,
            ],
        )
        self.health = Health(self.node)
        self.node.on_hello = lambda conn: conn.patch_same_name()
        self.node.on_signal = lambda conn, input_id, signal, meta: asyncio.create_task(self.send(signal.data))

    def call(self, method, path, params, timeout=30):
        """One request to the Zulip API. Runs in a thread. Returns the JSON reply, also for an API error."""
        body = urllib.parse.urlencode(params).encode()
        url = f"{self.site}/api/v1/{path}"
        if method == "GET":
            url, body = f"{url}?{body.decode()}", None
        request = urllib.request.Request(url, data=body, method=method, headers={"Authorization": self.auth})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as exc:
            try:
                return json.load(exc)
            except ValueError:
                raise exc from None

    def payload(self, event):
        message, flags = event["message"], event.get("flags", [])
        if message.get("sender_id") == self.user_id or message.get("sender_email") == self.email:
            return None  # my own message; the server may show my address as userN@..., so compare the ID
        direct = message.get("type") in ("private", "direct")
        mentioned = "mentioned" in flags or "wildcard_mentioned" in flags
        if not direct and self.deliver_what != "all" and not (mentioned and "mentions" in self.deliver_what):
            return None
        recipients = message.get("display_recipient")
        return {
            "sender": message.get("sender_email", ""),
            "sender_id": message.get("sender_id"),
            "sender_name": message.get("sender_full_name", ""),
            "kind": "direct" if direct else "channel",
            "channel": "" if direct else recipients,
            "topic": "" if direct else message.get("subject", ""),
            "to": [r.get("email") for r in recipients] if direct else [],
            "content": message.get("content", ""),
            "id": message.get("id"),
            "mentioned": mentioned,
        }

    def narrows(self):
        """What `deliver` chooses, as narrows of GET /messages (one request each)."""
        if self.deliver_what == "all":
            return [[]]
        narrows = [[{"operator": "is", "operand": "private"}]]
        if "mentions" in self.deliver_what:
            narrows.append([{"operator": "is", "operand": "mentioned"}])
        return narrows

    def messages_after(self, anchor):
        """The messages after the ID `anchor` of each narrow, oldest first, at most CATCH_UP. Runs in a thread."""
        found = {}
        for narrow in self.narrows():
            after = anchor
            while len(found) < CATCH_UP:
                params = {"anchor": after, "num_before": 0, "num_after": 100, "include_anchor": "false",
                          "narrow": json.dumps(narrow), "apply_markdown": "false"}  # fmt: skip
                reply = self.call("GET", "messages", params)
                if reply.get("result") != "success":
                    raise RuntimeError(reply.get("msg", "fetching messages failed"))
                batch = [m for m in reply.get("messages", []) if isinstance(m.get("id"), int) and m["id"] > after]
                found.update((m["id"], m) for m in batch)
                if reply.get("found_newest", True) or not batch:
                    break
                after = max(m["id"] for m in batch)
        return [found[key] for key in sorted(found)][:CATCH_UP]

    def newest(self):
        """The ID of the newest message the account can see, or 0. Runs in a thread."""
        params = {"anchor": "newest", "num_before": 1, "num_after": 0, "narrow": "[]", "apply_markdown": "false"}
        reply = self.call("GET", "messages", params)
        if reply.get("result") != "success":
            raise RuntimeError(reply.get("msg", "fetching messages failed"))
        return max([m["id"] for m in reply.get("messages", []) if isinstance(m.get("id"), int)] or [0])

    def remember(self, message_id):
        self.last_id = message_id
        try:
            durable.write_json(self.state_path, {"last_id": message_id})
        except OSError as exc:
            log.warning("the last message handed over cannot be kept: %s", exc)

    def take(self, message, flags, caught_up=False):
        """A message from the queue or from a catch-up: handed over if it is chosen and not taken before."""
        message_id = message.get("id")
        if isinstance(message_id, int):
            if message_id <= self.taken:
                return
            self.taken = message_id
        payload = self.payload({"message": message, "flags": flags})
        if payload is not None:
            if caught_up:
                payload["caught_up"] = True
            self.pending.append(payload)

    async def catch_up(self):
        """Before following a new queue: what arrived while there was none."""
        if self.last_id is None:  # the first start: from now on
            newest = await asyncio.to_thread(self.newest)
            self.taken = max(self.taken, newest)
            return self.remember(newest)
        missed = await asyncio.to_thread(self.messages_after, self.taken)
        before = len(self.pending)
        for message in missed:
            self.take(message, message.get("flags", []), caught_up=True)
        if len(self.pending) > before:
            log.info("caught up on %d messages that came while no queue was followed", len(self.pending) - before)

    async def listen(self):
        """Follow an event queue of the server; register a new one whenever the server forgets it, and catch up on
        what came meanwhile. Failures wait longer and longer, up to five minutes."""
        queue = last = None
        failures = 0
        while True:
            try:
                if queue is None:
                    if self.user_id is None:
                        me = await asyncio.to_thread(self.call, "GET", "users/me", {})
                        if me.get("result") != "success":
                            raise RuntimeError(me.get("msg", "users/me failed"))
                        self.user_id = me["user_id"]
                    reply = await asyncio.to_thread(
                        self.call, "POST", "register", {"event_types": '["message"]', "apply_markdown": "false"}
                    )
                    if reply.get("result") != "success":
                        raise RuntimeError(reply.get("msg", "register failed"))
                    await self.catch_up()  # a failure here registers again: nothing is skipped
                    queue, last = reply["queue_id"], reply["last_event_id"]
                    log.info("listening to %s as %s", self.site, self.email)
                reply = await asyncio.to_thread(
                    self.call, "GET", "events", {"queue_id": queue, "last_event_id": last}, 120
                )
                if reply.get("result") != "success":
                    if reply.get("code") == "BAD_EVENT_QUEUE_ID":
                        queue = None
                        continue
                    raise RuntimeError(reply.get("msg", "events failed"))
                for event in reply["events"]:
                    last = max(last, event["id"])
                    if event.get("type") == "message":
                        self.take(event["message"], event.get("flags", []))
                if failures:
                    log.info("listening works again after %d failures", failures)
                failures = 0
                self.health.worked()
            except Exception as exc:
                failures += 1
                log.warning("listening failed (%d in a row): %s", failures, exc)
                self.health.failed(f"{type(exc).__name__}: {exc}")
                await asyncio.sleep(min(RETRY[0] * 2 ** (failures - 1), RETRY[1]))

    async def deliver(self):
        """Hand over what arrived as soon as somebody subscribes to `message`, and mark it as read."""
        while True:
            handed = None
            while self.pending and self.node.send("message", jsonsig(self.pending[0], time=time.time())):
                handed = self.pending.popleft()["id"]
                self.delivered.append(handed)
            # what is kept is the last message handed over; with nothing left to hand over, the last one taken in
            # (what was not chosen, my own messages), so that a catch-up does not fetch those again
            done = self.taken if not self.pending else handed
            if isinstance(done, int) and done > (self.last_id or 0):
                self.remember(done)
            self.health.flush()
            if self.delivered and not self.config.get("mark_read", True):
                self.delivered = []  # someone else's account: leave its unread state alone
            if self.delivered and self.config.get("mark_read", True):
                ids, self.delivered = self.delivered, []
                try:
                    params = {"messages": json.dumps(ids), "op": "add", "flag": "read"}
                    reply = await asyncio.to_thread(self.call, "POST", "messages/flags", params)
                    if reply.get("result") != "success":
                        log.warning("marking as read failed: %s", reply.get("msg"))
                except Exception as exc:
                    log.warning("marking as read failed: %s", exc)
            await asyncio.sleep(0.5)

    async def present(self):
        """Report the account as present every minute; the server takes it for absent after 140 seconds."""
        params = {"status": "active", "ping_only": "true", "new_user_input": "false"}
        while True:
            delay = 60
            try:
                reply = await asyncio.to_thread(self.call, "POST", "users/me/presence", params)
                if reply.get("result") != "success":  # a bot has no presence, and is sent no email either
                    log.info("presence is not reported: %s", reply.get("msg"))
                    delay = 600
            except Exception as exc:
                log.warning("reporting presence failed: %s", exc)
            await asyncio.sleep(delay)

    async def send(self, request):
        try:
            if not isinstance(request, dict) or not isinstance(request.get("content"), str):
                raise ValueError('a request is a JSON object with "content"')
            if "channel" in request:
                params = {"type": "stream", "to": request["channel"], "topic": request.get("topic", "")}
            else:
                to = request.get("to")
                params = {"type": "private", "to": json.dumps([to] if isinstance(to, (str, int)) else list(to or []))}
            reply = await asyncio.to_thread(self.call, "POST", "messages", {**params, "content": request["content"]})
            if reply.get("result") != "success":
                raise RuntimeError(reply.get("msg", "send failed"))
        except Exception as exc:
            log.warning("sending failed: %s", exc)
            self.node.send("error", jsonsig({"error": f"{type(exc).__name__}: {exc}", "request": request}))

    async def run(self):
        await self.node.listen("127.0.0.1", self.port)
        tasks = [self.listen(), self.deliver()]
        if self.config.get("presence", True):  # off for a person's account: do not show them online around the clock
            tasks.append(self.present())
        await asyncio.gather(*tasks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data", required=True)
    parser.add_argument("--config", default="{}")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    otlp.attach("zulip")  # its logs go to the owner's telemetry too, when the kernel has it on
    asyncio.run(Zulip(args.port, args.data, json.loads(args.config)).run())
