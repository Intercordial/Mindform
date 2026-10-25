# Virtual world and interaction

The interaction layer shows minds and their environments to people. The shared
world is an environment (`World`); each mind's body in it is a module
(`WorldEnv : (World) -> ENV`); viewers (the web page, the desktop pet) are thin
clients of the world's WebSocket protocol (`docs/design/world-protocol.md`).

- **[W-1]** The world owns the world model; viewers receive a snapshot on
  connect and then every change caused by a mind's world actions (move, look,
  say, emote, status, object state).
- **[W-2]** The owner speaking into the world is an `owner` perception on the
  waking `world.speech` stream only for the minds addressed by name (or, if
  nobody is named, the host mind); the others receive it on the non-waking
  `world.overheard` stream. Speech between minds follows the same rule with
  trust `known`.
- **[W-3]** A mind's activity is mirrored into the world (thinking status;
  using its computer walks it to the desk and shows the command on the
  screen), so real-world actions have a visible counterpart in the virtual one.
- **[W-5]** One speaker at a time: a line waits for the floor, so all viewers
  hear speech in order and other minds perceive it when it is said. Minds
  addressing each other cool down (a bounded number of wakes per listener in
  a time window, reset when the owner speaks).
- **[W-4]** The world is an ordinary environment module: without it, a mind
  runs unchanged with its other environments (e.g. the terminal).
