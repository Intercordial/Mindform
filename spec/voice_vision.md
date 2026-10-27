# Voice and vision

- **[V-1]** Speech from the owner's microphone is recognized outside the mind
  and merged into utterances by pauses (a quiet window with a maximum wait)
  before it becomes a perception: one wake per thing said, not per recognized
  fragment. An utterance wakes the addressed mind (or the primary mind) on the
  interactive `voice.utterance` stream; the owner's window also says it in the
  plot, so a mind without a voice module still hears it as owner speech
  ([W-2]).
- **[V-2]** Vision comes from two separate modules: `glance` (a frame the owner
  chose to show, waking) and `watch` (continuous observation the owner turned
  on, latest frame only, never waking, stopped when the last viewer leaves).
  Pictures reach the model as image blocks of the dynamic context of the wake
  they arrived in.
- **[V-3]** Speech synthesis happens only when some viewer has audio on and uses
  the mind's own configured voice; the speech service key never leaves the
  server (browsers recognize speech with short-lived tokens).
- **[V-4]** A spoken line has a tone (given, or derived from the current facial
  expression). It is rendered with a matching speaking style when the mind's
  voice has one, and otherwise suggested with speaking rate and pitch; every
  value placed in the synthesis markup is escaped.

