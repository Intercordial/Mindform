#!/usr/bin/env python3
"""The Zulip module: a Patchbay node for one Zulip account, over the Zulip REST API.

    out message   application/json   a message that arrived: {"sender", "sender_id", "sender_name",
                                     "kind": direct|channel, "channel", "topic", "to", "content", "id", "mentioned",
                                     "why": direct|mention|followed|channel}
    out digest    application/json   quiet: the channel messages that were not handed over, every `digest_minutes`
                                     at most: {"from", "to", "topics": [{"channel", "stream_id", "topic", "count",
                                     "senders", "first_id", "last_id", "last"}]}
    in  send      application/json   {"to": address or user ID, or a list, "content"}  or  {"channel", "topic", "content"}
    in  follow    application/json   {"channel", "topic", "follow": true|false}: follow a topic, or no longer
    out error     application/json   a request that failed: {"error", "request"}
    out health    application/json   the server cannot be reached (after 5 failures in a row), and again when it can
                                     (see lib/health.py)

`deliver` chooses what arrives: "direct" (direct messages), "direct+mentions" (the default), "conversations" (also
every message of a topic the account follows: Zulip's followed topics, which the server can follow by itself for
the account, see the README) or "all" (every message of the channels the account is subscribed to). With
"conversations" and "all", what the users in `agents` (other Mindforms) write in a channel arrives only when it
mentions the account, and the channel messages that do not arrive are told in a digest, a quiet signal: the kernel
gives it to the mind with its next turn, and starts none for it. The API key comes from the environment variable
named by `key_env` (default ZULIP_API_KEY), so that several instances can watch several accounts.

While it runs, the node reports the account as present, and it marks each message it hands over as read: the
server then does not also send the message by email as one that was missed.

The server forgets an event queue that nobody polls for about ten minutes (a laptop that slept, a network that was
gone, the module stopped). Whenever the node registers a queue, it first fetches what arrived since the last
message it handed over (`state.json` in the data directory keeps its ID), with the same choice of what arrives, and
hands those over marked `"caught_up": true`. At the very first start nothing before it is delivered. What a digest
would have told meanwhile is not caught up.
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
from datetime import datetime
from pathlib import Path

import durable
import otlp
from health import PORT as HEALTH
from health import Health
from patchbay import Node, Port, jsonsig

log = logging.getLogger("zulip")
CATCH_UP = 500  # messages fetched at most after a lost queue
RETRY = (10, 300)  # seconds before listening again after a failure: the first, and at most
FOLLOWED = 3  # a user_topic's visibility_policy for a followed topic
DELIVER = ("direct", "direct+mentions", "conversations", "all")
MENTIONS = {"mentioned", "wildcard_mentioned", "stream_wildcard_mentioned", "topic_wildcard_mentioned"}  # flags


def iso(epoch):
    return datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")


def first_line(text, limit=80):
    line = next((part.strip() for part in text.splitlines() if part.strip()), "")
    return line if len(line) <= limit else line[: limit - 1] + "…"


class Zulip:
    def __init__(self, port, data, config):
        self.port, self.config = port, config
        self.site = config["site"].rstrip("/")
        self.email = config["email"]
        token = base64.b64encode(f"{self.email}:{os.environ.get(config.get('key_env', 'ZULIP_API_KEY'), '')}".encode()).decode()
        self.auth = f"Basic {token}"
        self.deliver_what = config.get("deliver", "direct+mentions")
        if self.deliver_what not in DELIVER:
            raise SystemExit(f"deliver is one of {', '.join(DELIVER)}, not {self.deliver_what!r}")
        # other Mindforms: in a channel, what they say arrives only when they mention the account
        self.agents = {str(who).lower() for who in config.get("agents", [])}
        self.digest_every = float(config.get("digest_minutes", 30)) * 60
        self.followed = set()  # (stream_id, topic in lower case): the topics the account follows
        self.gathered = {}  # (stream_id, topic in lower case) -> what the next digest says of the topic
        self.gathered_at = None  # when the first message of the next digest came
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
                ),
                Port("follow", ["application/json"], doc='{"channel", "topic", "follow": true|false}'),
            ],
            outputs=[
                Port("message", ["application/json"], doc=f"Zulip messages for {self.email} at {self.site}"),
                Port("digest", ["application/json"], doc="quiet: the channel messages that were not handed over"),
                Port("error", ["application/json"], doc="a request that failed"),
                HEALTH,
            ],
        )
        self.health = Health(self.node)
        self.node.on_hello = lambda conn: conn.patch_same_name()
        self.node.on_signal = lambda conn, input_id, signal, meta: asyncio.create_task(
            self.follow(signal.data) if input_id == "follow" else self.send(signal.data)
        )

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

    def why(self, message, flags):
        """Why a message is handed over (direct, mention, followed, channel), "digest" when only a digest tells of
        it, or None."""
        if message.get("sender_id") == self.user_id or message.get("sender_email") == self.email:
            return None  # my own message; the server may show my address as userN@..., so compare the ID
        if message.get("type") in ("private", "direct"):
            return "direct"
        if MENTIONS & set(flags) and self.deliver_what != "direct":
            return "mention"
        if self.deliver_what not in ("conversations", "all"):
            return None
        sender = {str(message.get("sender_id")), str(message.get("sender_email", "")).lower()}
        if not sender & self.agents:
            if self.deliver_what == "all":
                return "channel"
            if self.topic_key(message) in self.followed:
                return "followed"
        return "digest" if self.digest_every > 0 else None

    @staticmethod
    def topic_key(message):
        return message.get("stream_id"), str(message.get("subject", "")).lower()  # Zulip's topics ignore case

    def payload(self, message, flags, why):
        direct = why == "direct"
        mentioned = bool(MENTIONS & set(flags))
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
            "why": why,
        }

    def gather(self, message):
        """A channel message that is not handed over: for the next digest."""
        entry = self.gathered.setdefault(self.topic_key(message), {
            "channel": message.get("display_recipient", ""), "stream_id": message.get("stream_id"),
            "topic": message.get("subject", ""), "count": 0, "senders": [], "first_id": message.get("id"),
        })  # fmt: skip
        name = message.get("sender_full_name") or message.get("sender_email", "")
        entry["count"] += 1
        entry["senders"] += [name] if name not in entry["senders"] else []
        entry["last_id"], entry["last"] = message.get("id"), first_line(message.get("content", ""))
        if self.gathered_at is None:
            self.gathered_at = time.time()

    def topics_followed(self, user_topics):
        """The topics the account follows, from the server's `user_topics` at a registration."""
        self.followed = {(t.get("stream_id"), str(t.get("topic_name", "")).lower()) for t in user_topics if t.get("visibility_policy") == FOLLOWED}

    def topic_changed(self, event):
        """A `user_topic` event: the account followed a topic, or no longer does."""
        key = (event.get("stream_id"), str(event.get("topic_name", "")).lower())
        if event.get("visibility_policy") == FOLLOWED:
            self.followed.add(key)
        else:
            self.followed.discard(key)

    def narrows(self):
        """What `deliver` chooses, as narrows of GET /messages (one request each)."""
        if self.deliver_what == "all":
            return [[]]
        narrows = [[{"operator": "is", "operand": "private"}]]
        if self.deliver_what in ("direct+mentions", "conversations"):
            narrows.append([{"operator": "is", "operand": "mentioned"}])
        if self.deliver_what == "conversations":
            narrows.append([{"operator": "is", "operand": "followed"}])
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
        why = self.why(message, flags)
        if why == "digest":
            if not caught_up:  # a digest is of what came while the node listened
                self.gather(message)
        elif why is not None:
            payload = self.payload(message, flags, why)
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
                    kinds = ["message", "user_topic"] if self.deliver_what == "conversations" else ["message"]
                    reply = await asyncio.to_thread(
                        self.call, "POST", "register", {"event_types": json.dumps(kinds), "apply_markdown": "false"}
                    )
                    if reply.get("result") != "success":
                        raise RuntimeError(reply.get("msg", "register failed"))
                    if "user_topic" in kinds:
                        self.topics_followed(reply.get("user_topics", []))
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
                    elif event.get("type") == "user_topic":
                        self.topic_changed(event)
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

    async def digests(self):
        """Tell of the channel messages that were not handed over, `digest_minutes` after the first of them: a quiet
        signal, which the kernel gives to the mind with its next turn."""
        while True:
            if self.gathered and time.time() - self.gathered_at >= self.digest_every:
                topics = sorted(self.gathered.values(), key=lambda entry: entry["first_id"] or 0)
                digest = {"from": iso(self.gathered_at), "to": iso(time.time()), "topics": topics}
                if self.node.send("digest", jsonsig(digest, time=time.time(), quiet=True)):
                    self.gathered, self.gathered_at = {}, None
            await asyncio.sleep(1)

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

    async def follow(self, request):
        """Follow a topic (`"follow": true`, the default), or no longer follow it."""
        try:
            if not isinstance(request, dict) or not all(isinstance(request.get(k), str) for k in ("channel", "topic")):
                raise ValueError('a request is a JSON object with "channel" and "topic"')
            reply = await asyncio.to_thread(self.call, "GET", "get_stream_id", {"stream": request["channel"]})
            if reply.get("result") != "success":
                raise RuntimeError(reply.get("msg", "no such channel"))
            stream_id, follow = reply["stream_id"], request.get("follow", True) is not False
            params = {"stream_id": stream_id, "topic": request["topic"], "visibility_policy": FOLLOWED if follow else 0}
            reply = await asyncio.to_thread(self.call, "POST", "user_topics", params)
            if reply.get("result") != "success":
                raise RuntimeError(reply.get("msg", "following failed"))
            self.topic_changed({"stream_id": stream_id, "topic_name": request["topic"], "visibility_policy": params["visibility_policy"]})
        except Exception as exc:
            log.warning("following failed: %s", exc)
            self.node.send("error", jsonsig({"error": f"{type(exc).__name__}: {exc}", "request": request}))

    async def run(self):
        await self.node.listen("127.0.0.1", self.port)
        tasks = [self.listen(), self.deliver()]
        if self.deliver_what in ("conversations", "all") and self.digest_every > 0:
            tasks.append(self.digests())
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
