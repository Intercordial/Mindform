"""A module's connection to its service (a mailbox, a Zulip server), told to the mind on the output `health`: once
when it has failed `after` times in a row, and once when it works again. In between the module keeps trying by
itself; the mind is not told of every failure.

    {"ok": false, "since", "failures", "error"}      it has failed `after` times in a row, since `since`
    {"ok": true, "since", "until", "failures"}       it works again, after failing from `since` until `until`

Times are ISO 8601 with the offset. What cannot be sent yet (nobody has subscribed) is sent by `flush`.
"""

from __future__ import annotations

import time
from collections import deque
from datetime import datetime

from patchbay import Port, jsonsig

AFTER = 5  # failures in a row after which the mind is told
PORT = Port(
    "health",
    ["application/json"],
    doc='{"ok": false, "since", "failures", "error"} after repeated failures to reach the service; {"ok": true, "since", "until", "failures"} when it works again',
)


def iso(epoch):
    return datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")


class Health:
    def __init__(self, node, after=AFTER):
        self.node, self.after = node, after
        self.failures, self.since, self.told = 0, None, False
        self.queue = deque(maxlen=10)

    def failed(self, error):
        self.failures += 1
        self.since = self.since or time.time()
        if self.failures >= self.after and not self.told:
            self.told = True
            self.queue.append({"ok": False, "since": iso(self.since), "failures": self.failures, "error": str(error)[:300]})
        self.flush()

    def worked(self):
        if self.told:
            self.queue.append({"ok": True, "since": iso(self.since), "until": iso(time.time()), "failures": self.failures})
        self.failures, self.since, self.told = 0, None, False
        self.flush()

    def flush(self):
        while self.queue and self.node.send("health", jsonsig(self.queue[0], time=time.time())):
            self.queue.popleft()
