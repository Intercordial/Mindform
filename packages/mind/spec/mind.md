# Mind runtime

- **[M-1]** Before a perception enters the mind it passes a trust gate:
  `suspicious` perceptions go to a quarantine area and `stranger` perceptions to
  a pending area; neither wakes the mind nor enters its context automatically.
- **[M-2]** A rate gate bounds wakes per source and globally per hour (the owner is exempt
  from both and only has a generous safety bound; the budget cap bounds the cost). It counts
  wakes, not perceptions (a burst merged into one wake costs one slot), and
  system perceptions (heartbeats, alarms) count against the global bound.
  Beyond the bound, perceptions are queued and a wake is scheduled for when
  the bound allows it again, so nothing is stranded.
- **[M-3]** A mind processes one activation at a time. Perceptions arriving
  during an activation are buffered (see [P-4], [P-5]) and handled by the next
  one. The exception is the owner on an interactive stream: then everything
  buffered is delivered, between two steps, to a running conversation
  activation (and becomes part of what caused it), or a background activation
  ends after its current step ([M-8]).
- **[M-4]** Every wake produces an episode record: the perceptions, the actions
  with their results, the inner monologue, usage and cost. The history source
  of the organizer reads these records.
- **[M-5]** Alarms and the heartbeat schedule persist across restarts, and so do
  perceptions still buffered when the mind stops (they are delivered at the
  next start).
- **[M-6]** No failure inside a wake (organizer, backend, action) stops the
  mind: the wake ends with an error recorded in its episode and the mind keeps
  processing perceptions.
- **[M-7]** Heartbeats carry guidance rather than tasks: at night they ask for
  rest; by day every n-th heartbeat (a tunable of the mind's genome, 0 for
  never) invites one small action of the mind's own — a step on its goals or
  projects, or something it enjoys in the world — and the others lean towards
  rest.
- **[M-8]** A background activation yields to the owner: when the owner says
  something on an interactive stream, it ends after its current step (without
  an error; what it did so far is kept), and the conversation activation
  starts right away.
