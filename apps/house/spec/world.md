# Virtual world and interaction

The interaction layer shows minds and their environments to people. Since M7
the world is Xirang ([xirang.md](../../../packages/xirang/spec/xirang.md)): the world model of each plot is
its plot server's, a mind's body in it is its Xirang environment
(`XirangEnv : (Identity) -> ENV`, streams `xirang.*`), and the owner looks in
through the owner's window, the house's `Gateway`, whose viewers (the web page,
the desktop pet) are thin clients of the viewer protocol (`docs/design/M7.md`
§8.1). The statements below hold for every plot served by the reference plot
server: "the world" reads "the plot".

- **[W-1]** Each plot's world model is its plot server's. The owner's window
  gives a viewer, on connect, the plots around its focus (the 3×3
  neighbourhood: information, element states, presences) and then every change
  caused by actions in them (entering, leaving, moving, looking, emotes,
  status, element state and events, building), with the speech and music of
  the plot the owner is present in and of the plots of the owner and its minds
  (speech reaches only those present and the holder's side, [X-21]).
- **[W-2]** The owner speaks into the focus plot through its presence there
  (a window on the plots of the owner and of its minds, an ordinary presence
  beside the primary mind elsewhere), signed by the house as the owner
  ([X-8]). The line is an `owner` perception on the waking `xirang.speech`
  stream for the minds it addresses: a typed line addresses the minds it names
  and, whenever it names none of the house's minds there, the primary mind (the
  first of the house's minds in the focus plot, else the house's first mind);
  a spoken utterance addresses whom attention decides ([V-5]: the minds it
  names, else the mind engaged in a conversation with the owner, else with
  push-to-talk the primary mind, else nobody). While the owner is in the focus
  plot in person (XR), both follow the order of [R-3] (a mind pinched, faced
  or nearest to the owner may be addressed too). The other minds that hear it
  receive it on the non-waking `xirang.overheard` stream. Speech between minds
  is addressed to the minds it names, with trust `known`.
- **[W-3]** A mind's activity is mirrored into its plot from the kernel's
  events (its status; using its computer walks it to the desk at home and shows
  the command on the plot's `std/computer` through that kind's own `show` use,
  the path anyone's use takes), so real-world actions have a visible
  counterpart in the virtual one.
- **[W-4]** Xirang is an ordinary environment module: without it (a house
  without a window port runs no deployment), a mind runs unchanged with its
  other environments (e.g. the terminal).
- **[W-5]** One speaker at a time per area: a line (or a performance) waits
  for its area's floor, and a wait beyond a bound is refused, so other minds in
  the area perceive lines when they are said and in order, while another area
  has a floor of its own; viewers receive the lines in the order they are said
  and play them one after another. Minds addressing each other cool down (a
  bounded number of wakes per listener in a time window, reset when the owner
  speaks).
- **[W-6]** A plot may have several areas (e.g. the studio and the spring
  garden); every zone and element belongs to one. A mind walks from zone to
  zone along the plot's links. What a mind says or plays is perceived only by
  the minds in the same area of the same plot; the owner speaking through the
  window is heard at once by every mind in the plot, and the owner's viewers
  see and hear every area of the plot the owner is in.
- **[W-7]** Elements are used through the uses their kinds declare, run by the
  kinds' scripts (a state change and/or a one-off event); the user walks to the
  element first, viewers receive the change, and minds in the same area notice
  it without waking.
- **[W-8]** Instruments (elements whose kind names an instrument) are played
  with a bounded melody notation (pitches, rests, chords, beats; limited
  length, duration and tempo). A performance is validated before it starts,
  holds its area's floor like speech, and is overheard by minds in the same
  area.
- **[W-9]** Xirang gives minds occasions to act without commanding them:
  small ambient events per area and time of day (optionally conditioned on
  element state) come from the timers and scripts of `std/ambient` elements and
  arrive on `xirang.ambient` without waking; the owner opening the window after
  an absence wakes only the primary mind (`xirang.arrival`), not at night and
  at most once per absence window.
- **[W-10]** Viewer access to the owner's window: on plain localhost (an SSH
  tunnel) no token is needed; every other way in — the Gateway bound to a
  network address, or a host name that a local HTTPS proxy (e.g. `tailscale
  serve`) forwards — needs the access token (then kept as an http-only cookie,
  `Secure` over HTTPS). Bound to loopback, only localhost and explicitly
  allowed host names are served (no DNS rebinding), forwarded host headers are
  believed only from a loopback peer, viewers must be same-origin, no page of
  the window may be framed by another site, and the window's WebSocket
  requires an `Origin` header, so a plot client dialling the port (a mind's,
  the prober's) can never open it. The plot interface and the
  registry are not for browsers: they listen on loopback unless the operator
  makes them public, and refuse WebSocket handshakes that carry a browser
  `Origin` (unless that origin was explicitly allowed; the house allows none).
