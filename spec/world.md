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
  nobody is named, the host mind; while the owner is present in person, the
  minds chosen by the order of R-3); the others receive it on the non-waking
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
- **[W-6]** The world may have several areas (e.g. the studio and the spring
  garden); every zone and object belongs to one. A mind may walk to any zone.
  What a mind says or plays is perceived only by minds in the same area; the
  owner is heard by every mind, and viewers see and hear everything.
- **[W-7]** Objects are used through the uses their layout declares (a state
  change and/or a one-off event); the user walks to the object first, viewers
  receive the change, and minds in the same area notice it without waking.
- **[W-8]** Instruments are played with a bounded melody notation (pitches,
  rests, chords, beats; limited length, duration and tempo). A performance is
  validated before it starts, holds the floor like speech, and is overheard by
  minds in the same area.
- **[W-9]** The world gives minds occasions to act without commanding them:
  small ambient events per area and time of day (optionally conditioned on
  object state) arrive without waking; the owner returning after an absence
  wakes only the host mind, not at night and at most once per absence window.
- **[W-10]** Viewer access: on plain localhost (an SSH tunnel) no token is
  needed; every other way in — the server bound to a network address, or a
  host name that a local HTTPS proxy (e.g. `tailscale serve`) forwards —
  needs the access token (then kept as an http-only cookie, `Secure` over
  HTTPS). Bound to loopback, only localhost and explicitly allowed host names
  are served (no DNS rebinding), forwarded host headers are believed only from
  a loopback peer, and viewers must be same-origin.

