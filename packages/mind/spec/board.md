# Project board

`BoardEnv : (shared file, mind) -> ENV` — a board shared by the minds of one
house, for work that outlives a single wake.

- **[B-1]** The board is shared and persistent: every mind of the house reads
  and writes the same items (title, detail, status idea/doing/done/dropped,
  author, progress notes); a mind's change reaches the other minds in the same
  process on a non-waking stream, and the board survives restarts.
- **[B-2]** Board inputs are bounded and checked (lengths, statuses, item
  count; unknown ids are error results), writes are atomic under a file lock,
  and a damaged board file reads as an empty board instead of failing the mind.
