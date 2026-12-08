#!/usr/bin/env python3
"""The Zulip module: a Patchbay node for one Zulip account, over the Zulip REST API.

    out message   application/json   a message that arrived: {"sender", "sender_id", "sender_name",
                                     "kind": direct|channel, "channel", "topic", "to", "content", "id", "mentioned",
                                     "why": direct|mention|followed|channel}
    out badge     application/json   retained: the unread channel messages, as a phone's badge counts them:
                                     {"count", "text"?: the topics with the most of them, "Topic 5、Other 2"}
    in  send      application/json   {"to": address or user ID, or a list, "content"}  or  {"channel", "topic", "content"}
    in  follow    application/json   {"channel", "topic", "follow": true|false}: follow a topic, or no longer
    in  unread    application/json   {}: which topics have unread messages, answered on `unread`
    out unread    application/json   {"count", "topics": [{"channel", "stream_id", "topic", "count", "senders",
                                     "first_id", "last_id"}]}, the topic with the latest message first
    in  read      application/json   {"channel", "topic", "limit"?}: read a topic, answered on `read`
    out read      application/json   {"channel", "stream_id", "topic", "messages": [{"id", "sender", "sender_id",
                                     "sender_name", "time", "content", "unread"}], "left_out"}: the topic's unread
                                     messages (the newest `limit`), after up to 3 read ones; then they are read
    out error     application/json   a request that failed: {"error", "request"}
    out health    application/json   the server cannot be reached (after 5 failures in a row), and again when it can
                                     (see lib/health.py)

`deliver` chooses what arrives on `message`, and so wakes the mind: "direct" (direct messages), "direct+mentions"
(the default), "conversations" (also every message of a topic the account follows: Zulip's followed topics) or
"all" (every message of the channels the account is subscribed to). With "conversations" and "all", what the users
in `agents` (other Mindforms) write in a channel arrives only when it mentions the account. The rest is not pushed:
the badge tells how much there is, and the mind reads it when it wants to (`unread`, `read`), as a person with a
phone does. The API key comes from the environment variable named by `key_env` (default ZULIP_API_KEY), so that
several instances can watch several accounts.

While it runs, the node reports the account as present, and it marks each message it hands over as read: the
server then does not also send the message by email as one that was missed, and what stays unread on the server
is what the mind has not been given. When marking fails, it is tried again (after a second, doubled each time, up
to five minutes); until then the node itself leaves those messages out of what it counts and of what `read` gives
as unread. The badge is the server's count of the rest: the node takes the unread messages from the server at
registering and follows every change after (new messages, messages read anywhere, muting, subscriptions, messages
deleted or moved).

The server forgets an event queue that nobody polls for about ten minutes (a laptop that slept, a network that was
gone, the module stopped). Whenever the node registers a queue, it first fetches what arrived since the last
message it handed over (`state.json` in the data directory keeps its ID), with the same choice of what arrives, and
hands those over marked `"caught_up": true`; a server before Zulip 9.0, which cannot narrow to the followed topics,
is asked for every message instead. At the very first start nothing before it is delivered.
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
MARK_RETRY = (1, 300)  # seconds before marking as read again after a failure: the first, and at most
REFUSED = 3  # times in a row the server may refuse to mark messages as read before they are given up
MUTED, UNMUTED, FOLLOWED = 1, 2, 3  # a user_topic's visibility_policy
DELIVER = ("direct", "direct+mentions", "conversations", "all")
FOLLOWED_NARROW = [{"operator": "is", "operand": "followed"}]  # since Zulip 9.0
MENTIONS = {"mentioned", "wildcard_mentioned", "stream_wildcard_mentioned", "topic_wildcard_mentioned"}  # flags
EVENTS = ["message", "update_message_flags", "user_topic", "subscription", "delete_message", "update_message"]
BADGE_TOPICS = 2  # topics the badge's text names
SENDERS = 1000  # the newest unread messages `unread` looks at for who wrote them
CONTEXT = 3  # read messages that `read` gives before the first unread one
LIMIT = (30, 1000)  # unread messages `read` gives: by default, and at most
OWN = 5000  # the account's own unread messages fetched at once, at registering (the most GET /messages gives)
JSON = ["application/json"]


def iso(epoch):
    return datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")


def topic_key(stream_id, topic):
    return stream_id, str(topic).lower()  # Zulip's topics ignore case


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
        self.mark = config.get("mark_read", True)
        self.badge_on, self.badge_delay = config.get("badge", True), float(config.get("badge_seconds", 3))
        self.policies = {}  # (stream_id, topic in lower case) -> visibility_policy, for the topics that have one
        self.channels = {}  # stream_id -> {"name", "muted"}: the channels the account is subscribed to
        self.unread = {}  # message ID -> (stream_id, topic): the unread channel messages, as the server has them
        self.badge_due = None  # when (monotonic) the badge is to be told again, after a change
        self.badge_told = None  # the badge told last
        self.pending = deque(maxlen=1000)
        self.user_id = None
        self.to_mark = []  # IDs of messages handed over (on `message` or `read`) and not yet marked as read
        self.mark_failures = self.mark_refusals = 0  # in a row: failures of any kind, and the server's refusals
        self.mark_after = 0.0  # when (monotonic) marking as read may be tried again, after a failure
        self.marking = asyncio.Lock()  # one request to mark at a time
        self.state_path = Path(data) / "state.json"
        self.last_id = durable.load_json(self.state_path, {}, dict, log)[0].get("last_id")  # the last message handed over
        self.taken = self.last_id or 0  # the highest message ID taken in, handed over or not
        self.node = Node(
            config.get("id", "zulip"),
            inputs=[
                Port("send", JSON, doc='{"to": "a@b" | [...], "content"} | {"channel", "topic", "content"}'),
                Port("follow", JSON, doc='{"channel", "topic", "follow": true|false}'),
                Port("unread", JSON, doc="{}: the topics with unread messages, answered on unread"),
                Port("read", JSON, doc='{"channel", "topic", "limit"?}: the topic\'s unread messages, answered on read; then they are read'),
            ],
            outputs=[
                Port("message", JSON, doc=f"Zulip messages for {self.email} at {self.site}"),
                Port("badge", JSON, retain=True, doc='{"count", "text"?}: the unread channel messages, not muted'),
                Port("unread", JSON, doc='{"count", "topics": [{"channel", "stream_id", "topic", "count", "senders", "first_id", "last_id"}]}'),
                Port("read", JSON, doc='{"channel", "stream_id", "topic", "messages", "left_out"}'),
                Port("error", JSON, doc="a request that failed"),
                HEALTH,
            ],
        )
        self.health = Health(self.node)
        self.node.on_hello = lambda conn: conn.patch_same_name()
        requests = {"follow": self.follow, "unread": self.answer_unread, "read": self.answer_read}
        self.node.on_signal = lambda conn, input_id, signal, meta: asyncio.create_task(requests.get(input_id, self.send)(signal.data))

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

    def messages(self, narrow, anchor, before, after=0, include_anchor=True):
        """GET /messages: the messages of a narrow around an anchor, oldest first, and the reply. Runs in a thread."""
        params = {"anchor": anchor, "num_before": before, "num_after": after, "narrow": json.dumps(narrow),
                  "include_anchor": json.dumps(include_anchor), "apply_markdown": "false"}  # fmt: skip
        reply = self.call("GET", "messages", params)
        if reply.get("result") != "success":
            raise RuntimeError(reply.get("msg", "fetching messages failed"))
        return [m for m in reply.get("messages", []) if isinstance(m.get("id"), int)], reply

    # ------------------------------------------------------------------------------------- what arrives

    def mine(self, message):
        """Is it the account's own message? The server may show its address as userN@..., so the ID is compared."""
        return message.get("sender_id") == self.user_id or message.get("sender_email") == self.email

    def not_mine(self):
        """A narrow term that leaves out the account's own messages."""
        return {"operator": "sender", "operand": self.user_id, "negated": True}

    def why(self, message, flags):
        """Why a message is handed over (direct, mention, followed, channel), or None."""
        if self.mine(message):
            return None
        if message.get("type") in ("private", "direct"):
            return "direct"
        if MENTIONS & set(flags) and self.deliver_what != "direct":
            return "mention"
        if self.deliver_what not in ("conversations", "all"):
            return None
        if {str(message.get("sender_id")), str(message.get("sender_email", "")).lower()} & self.agents:
            return None
        if self.deliver_what == "all":
            return "channel"
        followed = self.policies.get(topic_key(message.get("stream_id"), message.get("subject", ""))) == FOLLOWED
        return "followed" if followed else None

    def payload(self, message, flags, why):
        direct = why == "direct"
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
            "mentioned": bool(MENTIONS & set(flags)),
            "why": why,
        }

    def narrows(self):
        """What `deliver` chooses, as narrows of GET /messages (one request each)."""
        if self.deliver_what == "all":
            return [[]]
        narrows = [[{"operator": "is", "operand": "private"}]]
        if self.deliver_what in ("direct+mentions", "conversations"):
            narrows.append([{"operator": "is", "operand": "mentioned"}])
        if self.deliver_what == "conversations":
            narrows.append(FOLLOWED_NARROW)
        return narrows

    def fetch_after(self, narrow, anchor, found):
        """The messages of a narrow after the ID `anchor`, into `found`, until it holds CATCH_UP. Runs in a thread."""
        after = anchor
        while len(found) < CATCH_UP:
            batch, reply = self.messages(narrow, after, 0, 100, include_anchor=False)
            batch = [m for m in batch if m["id"] > after]
            found.update((m["id"], m) for m in batch)
            if reply.get("found_newest", True) or not batch:
                break
            after = max(m["id"] for m in batch)

    def messages_after(self, anchor):
        """The messages after the ID `anchor` of each narrow, oldest first, at most CATCH_UP. Runs in a thread."""
        found = {}
        for narrow in self.narrows():
            try:
                self.fetch_after(narrow, anchor, found)
            except RuntimeError as exc:  # the server answered, and refused
                if narrow != FOLLOWED_NARROW:
                    raise
                # a server before Zulip 9.0 knows no is:followed: every message, of which `take` keeps the followed
                log.warning("catching up on every message, as the topics followed cannot be asked for: %s", exc)
                self.fetch_after([], anchor, found)
        return [found[key] for key in sorted(found)][:CATCH_UP]

    def newest(self):
        """The ID of the newest message the account can see, or 0. Runs in a thread."""
        return max([m["id"] for m in self.messages([], "newest", 1)[0]] or [0])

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
        if why is not None:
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

    # ------------------------------------------------------------------- the unread state, and the badge

    def registered(self, reply):
        """A queue was registered: the server's topics, subscriptions and unread messages as they are now."""
        self.policies = {
            topic_key(t.get("stream_id"), t.get("topic_name", "")): t["visibility_policy"]
            for t in reply.get("user_topics", [])
            if isinstance(t, dict) and t.get("visibility_policy")
        }
        self.channels = {}
        self.subscribed(reply.get("subscriptions", []))
        unread = reply.get("unread_msgs") or {}
        self.unread = {
            message_id: (entry.get("stream_id"), entry.get("topic", ""))
            for entry in unread.get("streams", [])
            if isinstance(entry, dict)
            for message_id in entry.get("unread_message_ids", [])
        }
        if unread.get("old_unreads_missing"):
            log.warning("the server tells only the newest of the account's unread messages: the badge counts fewer")

    def own_unread(self):
        """The IDs of the account's own messages the server has unread: those sent by a client that did not ask them
        read (through the API, by default). The registration's unread messages do not say who wrote them. Runs in a
        thread."""
        found, anchor, include = set(), "newest", True
        narrow = [{"operator": "is", "operand": "unread"}, {"operator": "sender", "operand": self.user_id}]
        while True:
            messages, reply = self.messages(narrow, anchor, OWN, include_anchor=include)
            found |= {m["id"] for m in messages}
            if not messages or reply.get("found_oldest", True):
                return found
            anchor, include = messages[0]["id"], False

    def subscribed(self, subscriptions):
        for sub in subscriptions:
            if isinstance(sub, dict) and isinstance(sub.get("stream_id"), int):
                self.channels[sub["stream_id"]] = {"name": sub.get("name", ""), "muted": bool(sub.get("is_muted", False))}

    def changed(self):
        """The unread state may have changed: the badge is told again in a moment, with whatever else changes by
        then."""
        if self.badge_due is None:
            self.badge_due = time.monotonic() + self.badge_delay

    def counted(self, stream_id, topic):
        """Does an unread message there count, as on a phone: a subscribed channel, not muted, in a topic not muted;
        in a muted channel, only a topic unmuted or followed."""
        channel = self.channels.get(stream_id)
        if channel is None:
            return False
        policy = self.policies.get(topic_key(stream_id, topic), 0)
        return policy in (UNMUTED, FOLLOWED) if channel["muted"] else policy != MUTED

    def given(self):
        """The IDs of the messages that are handed over or about to be, though the server has them unread still."""
        return set(self.to_mark) | {p["id"] for p in self.pending}

    def topics(self):
        """The unread messages that count, by topic: [{"stream_id", "topic", "ids"}], the topic named as its latest
        message names it. What is handed over, or about to be, is not counted, though the server has it unread."""
        found, given = {}, self.given()
        for message_id, (stream_id, topic) in sorted(self.unread.items()):
            if message_id not in given and self.counted(stream_id, topic):
                entry = found.setdefault(topic_key(stream_id, topic), {"stream_id": stream_id, "ids": []})
                entry["topic"] = topic
                entry["ids"].append(message_id)
        return list(found.values())

    def badge(self):
        topics = sorted(self.topics(), key=lambda t: (-len(t["ids"]), -t["ids"][-1]))
        badge = {"count": sum(len(t["ids"]) for t in topics)}
        if topics:
            badge["text"] = "、".join(f"{t['topic']} {len(t['ids'])}" for t in topics[:BADGE_TOPICS])
        return badge

    def took_event(self, event):
        """An event of the queue, other than a message: what it changes of the unread state."""
        kind = event.get("type")
        if kind == "user_topic":
            key = topic_key(event.get("stream_id"), event.get("topic_name", ""))
            if event.get("visibility_policy"):
                self.policies[key] = event["visibility_policy"]
            else:
                self.policies.pop(key, None)
        elif kind == "update_message_flags" and event.get("flag") == "read":
            if event.get("op") == "add" and event.get("all"):
                self.unread.clear()
            elif event.get("op") == "add":
                for message_id in event.get("messages", []):
                    self.unread.pop(message_id, None)
            elif event.get("op") == "remove":  # marked as unread again
                details = event.get("message_details") or {}
                for message_id in event.get("messages", []):
                    detail = details.get(str(message_id)) or {}
                    if detail.get("type") == "stream":
                        self.unread[message_id] = (detail.get("stream_id"), detail.get("topic", ""))
        elif kind == "subscription":
            if event.get("op") == "add":
                self.subscribed(event.get("subscriptions", []))
            elif event.get("op") == "remove":
                for sub in event.get("subscriptions", []):
                    if isinstance(sub, dict):
                        self.channels.pop(sub.get("stream_id"), None)
            elif event.get("op") == "update" and event.get("stream_id") in self.channels:
                if event.get("property") == "is_muted":
                    self.channels[event["stream_id"]]["muted"] = bool(event.get("value"))
                elif event.get("property") == "in_home_view":  # the name of old, meaning the opposite
                    self.channels[event["stream_id"]]["muted"] = not event.get("value")
        elif kind == "delete_message":
            deleted = set(event.get("message_ids", [event.get("message_id")]))
            for message_id in deleted:
                self.unread.pop(message_id, None)
            self.to_mark = [message_id for message_id in self.to_mark if message_id not in deleted]  # gone: no marking
        elif kind == "update_message" and ("new_stream_id" in event or "subject" in event):  # messages moved
            for message_id in event.get("message_ids", []):
                if message_id in self.unread:
                    stream_id, topic = self.unread[message_id]
                    self.unread[message_id] = (event.get("new_stream_id", stream_id), event.get("subject", topic))
        else:
            return
        self.changed()

    def took_message(self, message, flags):
        """A message of the queue: unread, if it is a channel message the account has not read, nor wrote."""
        if message.get("type") == "stream" and "read" not in flags and isinstance(message.get("id"), int) and not self.mine(message):
            self.unread[message["id"]] = (message.get("stream_id"), message.get("subject", ""))
            self.changed()
        self.take(message, flags)

    async def badges(self):
        """Tell the badge after a change, when the changes of a moment are in, if it is not what was told last."""
        while True:
            if self.badge_due is not None and time.monotonic() >= self.badge_due:
                self.badge_due, badge = None, self.badge()
                if badge != self.badge_told:
                    self.node.send("badge", jsonsig(badge, time=time.time(), flush=True))
                    self.badge_told = badge
            await asyncio.sleep(0.2)

    async def mark_read(self):
        """Mark what was handed over as read on the server. When that fails, the same messages are tried again later
        (MARK_RETRY), and meanwhile they count neither on the badge nor as unread for `read`; only what the server
        refuses REFUSED times in a row (a message deleted while no queue was followed) is given up."""
        async with self.marking:
            if self.to_mark and time.monotonic() >= self.mark_after:
                await self.mark_now()

    async def mark_now(self):
        ids = sorted(set(self.to_mark))
        refused = False
        try:
            params = {"messages": json.dumps(ids), "op": "add", "flag": "read"}
            reply = await asyncio.to_thread(self.call, "POST", "messages/flags", params)
            if reply.get("result") != "success":
                refused = reply.get("code") != "RATE_LIMIT_HIT"  # too many requests is no refusal: wait, and again
                raise RuntimeError(reply.get("msg", "marking as read failed"))
        except Exception as exc:
            self.mark_failures += 1
            self.mark_refusals = self.mark_refusals + 1 if refused else 0
            if self.mark_refusals >= REFUSED:
                log.warning("the server refused %d times to mark %s as read: given up: %s", REFUSED, ids, exc)
                self.mark_failures = self.mark_refusals = 0
            else:
                delay = min(MARK_RETRY[0] * 2 ** (self.mark_failures - 1), MARK_RETRY[1])
                self.mark_after = time.monotonic() + delay
                log.warning("marking %d messages as read failed (%d in a row), again in %d seconds: %s", len(ids), self.mark_failures, delay, exc)
                return
        else:
            self.mark_failures = self.mark_refusals = 0
            for message_id in ids:
                self.unread.pop(message_id, None)
        done = set(ids)
        self.to_mark = [message_id for message_id in self.to_mark if message_id not in done]  # not those added meanwhile
        self.changed()

    # --------------------------------------------------------------------------------------- listening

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
                    params = {"event_types": json.dumps(EVENTS), "apply_markdown": "false", "include_subscribers": "false"}
                    reply = await asyncio.to_thread(self.call, "POST", "register", params)
                    if reply.get("result") != "success":
                        raise RuntimeError(reply.get("msg", "register failed"))
                    self.registered(reply)
                    if self.unread:  # my own messages are never unread to me, whatever the server has
                        for message_id in await asyncio.to_thread(self.own_unread):
                            self.unread.pop(message_id, None)
                    await self.catch_up()  # a failure here registers again: nothing is skipped
                    self.badge_due, self.badge_told = time.monotonic(), None  # told at once, even when it is the same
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
                        self.took_message(event["message"], event.get("flags", []))
                    else:
                        self.took_event(event)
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
                if self.mark:  # not for someone else's account: its unread state is left alone
                    self.to_mark.append(handed)
                self.changed()  # no longer about to be handed over
            # what is kept is the last message handed over; with nothing left to hand over, the last one taken in
            # (what was not chosen, my own messages), so that a catch-up does not fetch those again
            done = self.taken if not self.pending else handed
            if isinstance(done, int) and done > (self.last_id or 0):
                self.remember(done)
            self.health.flush()
            await self.mark_read()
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

    # ---------------------------------------------------------------------------------------- requests

    def failed(self, what, exc, request):
        log.warning("%s failed: %s", what, exc)
        self.node.send("error", jsonsig({"error": f"{type(exc).__name__}: {exc}", "request": request}))

    async def send(self, request):
        try:
            if not isinstance(request, dict) or not isinstance(request.get("content"), str):
                raise ValueError('a request is a JSON object with "content"')
            if "channel" in request:
                params = {"type": "stream", "to": request["channel"], "topic": request.get("topic", "")}
            else:
                to = request.get("to")
                params = {"type": "private", "to": json.dumps([to] if isinstance(to, (str, int)) else list(to or []))}
            params.update(content=request["content"], read_by_sender="true")  # by default, not for a client of the API
            reply = await asyncio.to_thread(self.call, "POST", "messages", params)
            if reply.get("result") != "success":
                raise RuntimeError(reply.get("msg", "send failed"))
        except Exception as exc:
            self.failed("sending", exc, request)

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
            self.took_event({"type": "user_topic", "stream_id": stream_id, "topic_name": request["topic"], "visibility_policy": params["visibility_policy"]})
        except Exception as exc:
            self.failed("following", exc, request)

    def senders(self):
        """Who wrote the newest unread messages: message ID -> name. Runs in a thread."""
        found, _ = self.messages([{"operator": "is", "operand": "unread"}, self.not_mine()], "newest", SENDERS)
        return {m["id"]: m.get("sender_full_name") or m.get("sender_email", "") for m in found}

    async def answer_unread(self, request):
        """`unread`: the topics with unread messages that count (those of the badge), the latest first, with who
        wrote them (as far as the newest SENDERS unread messages tell)."""
        try:
            topics = self.topics()
            names = await asyncio.to_thread(self.senders) if topics else {}
            answer = []
            for topic in sorted(topics, key=lambda t: -t["ids"][-1]):
                senders = []
                for message_id in topic["ids"]:
                    name = names.get(message_id)
                    senders += [name] if name and name not in senders else []
                channel = self.channels.get(topic["stream_id"], {}).get("name", "")
                answer.append({"channel": channel, "stream_id": topic["stream_id"], "topic": topic["topic"], "count": len(topic["ids"]),
                               "senders": senders, "first_id": topic["ids"][0], "last_id": topic["ids"][-1]})  # fmt: skip
            self.node.send("unread", jsonsig({"count": sum(t["count"] for t in answer), "topics": answer}, time=time.time()))
        except Exception as exc:
            self.failed("telling the unread topics", exc, request)

    def topic_messages(self, channel, topic, limit):
        """A topic's newest `limit` unread messages, after up to CONTEXT read ones before the first of them (the
        newest CONTEXT messages when none is unread), and whether older unread ones were left out. Runs in a thread:
        it touches nothing the event loop changes."""
        narrow = [{"operator": "stream", "operand": channel}, {"operator": "topic", "operand": topic}]
        # one more than given: the server's found_oldest is false whenever it gives as many as asked for, older or not
        unread, _ = self.messages([*narrow, {"operator": "is", "operand": "unread"}, self.not_mine()], "newest", limit + 1)
        more, unread = len(unread) > limit, unread[-limit:]
        if unread:
            before, _ = self.messages(narrow, unread[0]["id"], CONTEXT, include_anchor=False)
            context = []
            for message in reversed(before):  # the read ones just before; one left out (unread) ends them
                if "read" not in message.get("flags", []) and not self.mine(message):  # mine is never unread to me
                    break
                context.insert(0, message)
        else:
            context, _ = self.messages(narrow, "newest", CONTEXT)
        return context, unread, more

    async def answer_read(self, request):
        """`read`: a topic's unread messages, with a little before them; then they are read (unless `mark_read` is
        off)."""
        try:
            if not isinstance(request, dict) or not isinstance(request.get("topic"), str):
                raise ValueError('a request is a JSON object with "channel" and "topic"')
            channel, limit = request.get("channel"), request.get("limit", LIMIT[0])
            if isinstance(channel, bool) or not isinstance(channel, (str, int)) or channel == "":
                raise ValueError('"channel" is the name of a channel, or its stream_id')
            if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= LIMIT[1]:
                raise ValueError(f'"limit" is a number from 1 to {LIMIT[1]}')
            context, unread, more = await asyncio.to_thread(self.topic_messages, channel, request["topic"], limit)
            left_out = 0
            if more:  # how many, as far as the unread state tells; counted here, where it changes, not in the thread
                key = topic_key(unread[0].get("stream_id"), unread[0].get("subject", request["topic"]))
                left_out = max(sum(1 for at in self.unread.values() if topic_key(*at) == key) - len(unread), 1)
            # what was handed over on `message` (or is about to be) and is not yet marked as read is not new here
            shown, fresh = context + unread, {m["id"] for m in unread} - self.given()
            answer = {
                "channel": shown[-1].get("display_recipient", "") if shown else channel,
                "stream_id": shown[-1].get("stream_id") if shown else (channel if isinstance(channel, int) else None),
                "topic": shown[-1].get("subject", "") if shown else request["topic"],
                "messages": [
                    {"id": m["id"], "sender": m.get("sender_email", ""), "sender_id": m.get("sender_id"), "sender_name": m.get("sender_full_name", ""),
                     "time": iso(m["timestamp"]) if isinstance(m.get("timestamp"), (int, float)) else None,
                     "content": m.get("content", ""), "unread": m["id"] in fresh}  # fmt: skip
                    for m in shown
                ],
                "left_out": left_out,
            }
            self.node.send("read", jsonsig(answer, time=time.time()))
            if fresh and self.mark:  # with what `message` hands over: tried again as that is, when it fails
                self.to_mark += sorted(fresh)
                self.changed()
                await self.mark_read()
        except Exception as exc:
            self.failed("reading", exc, request)

    async def run(self):
        await self.node.listen("127.0.0.1", self.port)
        tasks = [self.listen(), self.deliver()]
        if self.badge_on:
            tasks.append(self.badges())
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
