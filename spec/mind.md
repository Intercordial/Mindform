# Mind runtime

- **[M-1]** Before a perception enters the mind it passes a trust gate:
  `suspicious` perceptions go to a quarantine area and `stranger` perceptions to
  a pending area; neither wakes the mind nor enters its context automatically.
- **[M-2]** A rate gate bounds wakes per source and globally per hour; beyond
  the bound, perceptions are queued for the next wake instead of waking the mind.
- **[M-3]** A mind processes one wake at a time. Perceptions arriving during a
  wake are buffered (see [P-4], [P-5]) and handled by the next wake.
- **[M-4]** Every wake produces an episode record: the perceptions, the actions
  with their results, the inner monologue, usage and cost. The history source
  of the organizer reads these records.
- **[M-5]** Alarms and the heartbeat schedule persist across restarts.
