# Perceptions

A perception is anything that reaches a mind from outside. The sequence of a
mind's wakes forms an observation → action sequence in the RL sense, except that
observations arrive at irregular times.

```
Perception = { id, source, stream, kind, modality, payload, ts, trust }
```

- **[P-1]** Every wake is caused by perceptions. There is no other wake-up
  mechanism: heartbeats and self-set alarms are perceptions of the time
  environment.
- **[P-2]** A perception names the environment (`source`) and the stream
  (`stream`) it came from. The stream must be declared by that environment;
  perceptions on undeclared streams are dropped.
- **[P-3]** A perception carries one trust level: `system` (the mind's own
  environments), `owner`, `known` (known peers), `stranger`, `suspicious`.
  The trust level is assigned by the environment that produced the
  perception, never by the content of the payload.
- **[P-4]** Each stream declares an overflow policy that applies while the mind
  is busy: `keep_all[:N]` (keep everything up to a safety cap N, then evict the
  oldest), `latest` (keep only the newest), `drop_old:N`, `drop_new:N`.
  Publishers never block.
- **[P-5]** All perceptions buffered while the mind was busy are delivered
  together in the next wake, in arrival order. Perceptions merged away by a
  `latest` stream are reported as coalesced; perceptions lost to any other
  policy are reported as dropped. Nothing is lost silently.
- **[P-6]** A stream may be declared non-waking: its perceptions are delivered
  with the next wake but never trigger one.
