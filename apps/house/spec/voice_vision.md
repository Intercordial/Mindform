# Voice and vision

- **[V-1]** Speech from the owner's microphone is recognized outside the mind
  and merged into utterances by pauses (a quiet window with a maximum wait)
  before it becomes a perception: one wake per thing said, not per recognized
  fragment. An utterance wakes the mind it is for ([V-5]; with the owner there
  in person, [R-3]) on the interactive `voice.utterance` stream; the owner's
  window also says it in the plot, so a mind without a voice module still
  hears it as owner speech ([W-2]).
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
- **[V-5]** Attention decides whom an utterance is for. The minds named in it
  get it; otherwise the mind engaged in a conversation with the owner, if any;
  otherwise, with push-to-talk, the host mind, and in hands-free mode (the
  microphone always on) nobody. While the owner is there in person (XR),
  [R-3] adds a mind pinched to those named, puts a mind faced before the
  conversation and the mind nearest to the owner before the host. A mind becomes engaged when the owner
  addresses it, by voice or typed (typed speech that names nobody goes to the
  host and engages it), and addressing others ends it; the engagement lasts a
  window (75 s by default) after the owner last addressed it or it last
  spoke; an unnamed follow-up it receives does not extend it. Speech that is
  for nobody wakes none: it reaches the minds as overheard, said in the plot
  only on the plots of the owner and its minds and only while nobody but the
  owner and the house's minds is present there (elsewhere hands-free talk to
  nobody stays with the owner). An utterance is hands-free
  only if all of its segments were. Names written in Latin letters count as
  whole words, anywhere, in every mode. In hands-free speech any other name
  than the full display name counts only where it calls someone: after the
  start of the speech, a pause, a space or an interjection ("嘿", "喂", "啊"…),
  and followed by a pause (a comma, "！", "？", "~"…), a space, the end or
  "you" ("你", "您"); or followed by a comma-like pause ("，", "、", "！", "~")
  or a space and more words, if it is longer than one character and not a
  possessed noun ("…的未来"). So words that merely contain a name
  ("未来几天", "门铃") wake nobody; push-to-talk, typed and mind-to-mind
  speech match names anywhere.
- **[V-6]** Barge-in: in hands-free mode with headphones (so what the
  microphone hears is not her voice from the speakers), the owner starting to
  talk while speech audio plays stops the characters playing there and tells
  the owner's window which. The window cuts the last line of that mind of the
  house if its floor window (with a slack of 2 s for the viewer playing behind
  the server) still contains the present, or, if the viewer named none, the
  line whose floor window contains the present: every viewer is told to stop
  that mind's speech audio, never before the line itself reached it, the
  plot server releases the rest of its floor, asked by the mind's operator
  only (a line of another speaker already queued behind it keeps its turn; a
  line of the same mind that was waiting is not said, and the mind is told
  so), and the next owner speech that reaches that mind within two minutes
  carries a one-shot note for the mind that it was interrupted while saying
  that (clipped) line and may not have been heard to the end.
