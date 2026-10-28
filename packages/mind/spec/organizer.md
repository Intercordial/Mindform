# Context organizer

The context organizer is a mind's DNA: it decides, for every wake, what the
mind is made of at that moment.

```
organize(ontology, modules, history, wake) -> [Segment]
Segment = { tier: stable | semi | dynamic, key, content, cache_ttl? }
```

The organizer is general (dynamic): any source may be re-read every wake, which
allows retrieval and memory organization. The incremental organization of a
growing transcript is the special case in which earlier segments stay
byte-identical between wakes.

A policy draws segments from sources: the constitution (`asset:constitution`),
ontology files (`file:<path>`, `glob:<pattern>`), the diary, the history,
recalled notes, the wake's perceptions, and the modules' own contributions:
`module:instructions` (the stable usage notes of every module, sorted by name),
`module:observe` (their current state) and `module:<module>/<segment>` (a
context segment one module declares, see [O-9]). The older names
`env:instructions` and `env:observe` are accepted as aliases and read as the
`module:` sources, so the same rules apply to them.

- **[O-1]** The organizer's policy is data: a parameter of the organizer in
  the mind's definition (a content-addressed text, or the operator's policy),
  mirrored in the ontology as `organizer.toml`, so the mind can change how its
  own context is assembled through its design environment ([G-2]; recursive
  self-modification). The organizer reads the mirror at every activation.
- **[O-2]** Segments are emitted in tier order: all `stable`, then all `semi`,
  then all `dynamic`. Only stable segments (framework- and mind-authored text)
  form the system prompt; semi and dynamic segments, in that order, open the
  first user message of the wake. Cache breakpoints work the same in both.
- **[O-3]** The constitution segment is always first, whatever the policy says.
- **[O-4]** A policy must contain the `wake:perceptions` source. A policy that
  fails validation is rejected when written through the self module
  (the file stays unchanged); if an invalid policy is found on disk, the last
  valid policy is used and the mind is told so in a dynamic segment.
- **[O-5]** Cache control is explicit: a breakpoint with a TTL (`5m` or `1h`)
  is placed after the last segment of the stable and semi tiers and after any
  segment that requests one. A `1h` breakpoint never follows a `5m` one, and
  at most three breakpoints are placed (one is left for the tool loop). In a
  session ([O-10]) the request needs two of the provider's four (an anchor
  before the current activation and the moving one), so the backend leaves
  out one of the first user message's breakpoints (a `5m` one, else the
  earliest); the anchor's cache entry covers that prefix within the session.
- **[O-6]** Stable segments must be byte-identical across wakes unless the
  underlying files or module configuration changed: no timestamps,
  random ids or unordered collections in them.
- **[O-8]** External text never becomes part of the system prompt: sources
  whose content changes every wake or comes from outside the mind (the
  perceptions, module state, recalled notes, today's diary) are only
  allowed in the dynamic tier, the history source may not be stable, and text
  from others is rendered as quoted, single-line, length-capped data.
- **[O-7]** The recent-history source is incremental: one segment per past
  wake with absolute timestamps, inside a window whose start only moves in
  jumps, so between most consecutive wakes the earlier history segments are
  unchanged and the new wake is appended.
- **[O-9]** Modules may declare context segments (a name, the most stable tier
  the content may be placed in, a description and a render function); an
  organizer policy references them as `module:<module>/<segment>`. A segment
  may only be placed in the tier it declares or a less stable one; segments
  declared stable or semi must render deterministically (the same state gives
  the same bytes), and a segment that carries text from outside the mind
  (written by others) must be declared dynamic, as [O-8] requires of such
  sources. A policy is checked only for the syntax of such a source:
  while the module is not attached the segment is silently left out, and a
  segment the module does not declare, or one placed in a tier more stable
  than declared, is left out with a note to the mind.
- **[O-10]** On the interactive route, consecutive activations continue one
  session. Its first request is organized as usual; each later activation
  appends to the same transcript only what is new: the perceptions, the
  dynamic segments whose content changed since they were last shown, and the
  mind's other wakes since its last activation, with a change of effort as a
  turn of its own. Within a session the stable and semi segments, the tools
  and every earlier message stay unchanged, so the provider's prefix cache
  keeps serving them. The background route organizes every activation from
  scratch.
- **[O-11]** The policy's `[session]` table (bounds-checked; when absent its
  defaults apply and sessions are on) decides when a session is reorganized,
  that is dropped so that the next conversation is organized from the files
  again: after an idle gap, on a new day, or when the context grew past a size
  that a fresh session would be under. A session is also reorganized when it
  is asked for, when the last activation ended early, and when the model, the
  tools, the action encoding, the policy or the stable segments change. Before
  a size-triggered reorganization the mind gets one more activation on the
  session to save what lives only in the conversation.
