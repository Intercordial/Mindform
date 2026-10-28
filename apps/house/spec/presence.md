# Owner presence (XR)

The owner may visit Xirang in person, through a viewer of the owner's window
in immersive mode (WebXR, e.g. a Vision Pro). That viewer reports the owner's
head in the window's focus plot (position in plot-local metres, heading, the
character it faces), what the owner points at and gestures (viewer protocol
v2, `docs/design/world-protocol.md`, "XR additions"). The house's `Gateway`
turns this into a few semantic perceptions for each house mind's `presence`
module (`Presence : () -> ENV`, applied only to a mind whose plan has its body
`xirang`; streams `presence.*`) and into the addressing of the owner's speech
(`mindform.presence`, `mindform.xr`). Below, "the owner's area" is the area of
the focus plot whose floor contains the owner's head (the first floor polygon
of the plot's information that does), and "a place" is a zone of that area.

- **[R-1]** Raw XR signals never reach a mind. A mind perceives the owner's
  presence only on a semantic change (arrived, left, changed area, came close,
  stepped away, looked at this mind for a while, gestured at it), built from
  validated data only, on bounded `latest` streams (gestures: a small
  `keep_all` buffer), as text without coordinates. Arrivals, area changes and
  its observation name the owner's area and the nearest place of that area
  (the owner is near it within 2 m, else a few metres from it), in the
  holder's words only on the plots of the owner (elsewhere, its minds' plots
  included, by their ids); the observation also gives a rounded distance
  (house minds in the owner's area) and whom the owner faces. The module
  yields nothing without the owner's window or without the mind's body in its
  plan, and perceives nothing while that body is not attached to the window.
- **[R-2]** The owner's body exists only in the owner's window: the owner's
  presence in the plot is unchanged ([X-8], [W-2], [W-6]), nothing of the body
  is sent to a plot server, and other houses and visitors perceive nothing of
  it. It is limited to the focus plot: samples of another plot are ignored;
  while the body exists the window neither follows the primary mind nor
  obeys viewers' focus requests, and a focus change ends it. At most one
  viewer owns the body: the first one that reports being immersed. Another
  viewer cannot take it over while it lasts; the body ends when its viewer
  leaves immersion, disconnects or has sent no sample for 15 s (viewers send
  one at least every 5 s), or the window stops, and only the owning viewer may
  point, gesture or give speech hints. A malformed message (wrong types,
  non-finite or out-of-range numbers, unknown ids, unbounded strings, invalid
  JSON) is ignored without closing the connection, and presence input is
  rate-limited per connection (token buckets per message type).
- **[R-3]** The owner's speech is for, in this order: (1) when the owner
  pinched a house mind present in the focus plot while saying it, that mind
  together with every mind named in it; (2) else every mind named ([V-5]); (3)
  else the house mind the owner was facing while saying it; (4) else, for
  spoken words, the mind engaged in a conversation with the owner ([V-5]); (5)
  else, with push-to-talk or typed, while the owner has a body, the house mind
  in the owner's area nearest to the owner (ties by name), and without a body
  (or nobody in that area) the primary mind; hands-free, nobody. Where the
  owner is a guest (someone else's plot: heard only in the area of the owner's
  presence there, [W-6]), (1), (3) and (5) count only the house minds in that
  area: a hint at a mind elsewhere is ignored. Typed speech has no hints.
  Hints come only from the viewer owning the body; an utterance takes its
  strongest hint (a pinch over facing, the latest of a kind). The minds chosen
  by (1), (3) or (5) with a body become engaged ([V-5]) and are told why, in a
  note on the perception. Every mind still hears the owner ([W-6]): the others
  overhear it.
- **[R-4]** On the plots of the owner and of its minds, a referent the owner
  pointed at (an element of the plot, or someone present there) at most 10 s
  before speech was dispatched travels with the addressed perceptions as a
  note naming it (it is used once), and the note stays with that perception
  in the episode history. It is named from trusted data only: an element by
  its kind's name in the published vocabulary and its id, a house mind by its
  name, anyone else as a visitor by a short fingerprint. Pointing elsewhere is
  ignored. A note rides only on the utterance it was made for, by either path
  (the voice module or the plot's speech).
- **[R-5]** Of the presence streams only gestures wake a mind, at most one per
  mind per 20 s.
- **[R-6]** Without a body, or without any presence module, the addressing
  and the perceptions of owner speech are exactly those of [W-2], [V-1] and
  [V-5] (hints are ignored, no notes).
- **[R-7]** Viewer telemetry (`xr_debug`, debug pages only) is written only
  under `runs/xr/` (one JSONL file per day, deleted after 14 days), bounded
  per message (the long strings of oversized data are clipped, or the data is
  replaced by a truncation marker when that is not enough), per connection
  (rate, and at most a quarter of a day's bytes) and per day (file size; the
  first time a bound is hit a warning is logged), with known secrets and the
  window's access token redacted; it never reaches a mind or another viewer.
  Debug pages, and only they, are told when a new viewer build is on disk.
