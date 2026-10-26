# Owner presence (XR)

The owner may visit the shared world in person, through a viewer in immersive
mode (WebXR, e.g. a Vision Pro). That viewer reports the owner's head (area,
position, heading, the character it faces), what the owner points at and
gestures (`docs/design/world-protocol.md`); the world turns this into a few
semantic perceptions for each mind's `presence` module
(`PresenceEnv : (World) -> ENV`, requiring the mind's body `world`) and into
the addressing of the owner's speech (`mindform.presence`, `mindform.xr`).

- **[R-1]** Raw XR signals never reach a mind. A mind perceives the owner's
  presence only on a semantic change (arrived, left, changed area, came close,
  stepped away, looked at this mind for a while, gestured at it), built from
  validated ids only, on bounded `latest` streams (gestures: a small
  `keep_all` buffer), as text without coordinates. Arrivals, area changes and
  its observation name the area and the nearest place of that area (the owner
  is near it within 2 m, else a few metres from it); the observation also
  gives a rounded distance and whom the owner faces.
- **[R-2]** At most one viewer owns the owner's body: the first one that
  reports being immersed. Another viewer cannot take it over while it lasts;
  the body ends when its viewer leaves immersion, disconnects or has sent no
  sample for 15 s (viewers send one at least every 5 s), or the world stops,
  and only the owning viewer may point or gesture. A malformed message (wrong
  types, non-finite or out-of-range numbers, unknown ids, unbounded strings,
  invalid JSON) is ignored without closing the connection, and presence input
  is rate-limited per connection (token buckets per message kind).
- **[R-3]** The owner's speech is for, in this order: (1) when the owner
  pinched a mind while saying it, that mind together with every mind named in
  it; (2) else every mind named; (3) else the mind the owner was facing while
  saying it; (4) else, while the owner has a body, the mind in the owner's
  area nearest to the owner (ties by id); (5) else the host. Hints come only
  from the viewer owning the body; an utterance takes its strongest hint (a
  pinch over facing, the latest of a kind). A mind chosen by (1), (3) or (4)
  is told why, in a note on the perception. Every mind still hears the owner
  (W-6): the others overhear it.
- **[R-4]** A referent (an object of the layout or an agent) the owner pointed
  at at most 10 s before speech was dispatched travels with the addressed
  perception as a note naming it (it is used once), and the note stays with
  that perception in the episode history.
- **[R-5]** Of the presence streams only gestures wake a mind, at most one per
  mind per 20 s.
- **[R-6]** Without a body, or without any presence module, the addressing
  and the perceptions of owner speech are exactly those of W-2 and V-1 (hints
  are ignored, no notes).
- **[R-7]** Viewer telemetry (`xr_debug`, debug pages only) is written only
  under `runs/xr/` (one JSONL file per day, deleted after 14 days), bounded
  per message (the long strings of oversized data are clipped, or the data is
  replaced by a truncation marker when that is not enough), per connection
  (rate, and at most a quarter of a day's bytes) and per day (file size; the
  first time a bound is hit a warning is logged), with known secrets redacted;
  it never reaches a mind or another viewer. Debug pages are told when a new
  viewer build is on disk.
