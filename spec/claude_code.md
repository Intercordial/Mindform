# Claude Code as an environment

`ClaudeCodeEnv : (workspace, mind) -> ENV` — the owner's Claude Code
subscription as a contractor the mind can hire for heavy work. The mind's own
wakes still run on its configured backend; the contractor is the official
`claude` CLI in headless mode, using the owner's own login, which Mindform never
handles.

- **[K-1]** A job runs the CLI restricted to file tools inside a workspace of
  its own (no tools that run commands or code, the owner's settings, hooks and
  MCP servers not loaded, nothing outside the workspace approvable), in a
  minimal process environment without API keys. Its final report arrives on a
  waking result stream as outside text, with the files it changed; the mind
  can read workspace files (confined to the workspace) and continue a job's
  conversation.
- **[K-2]** Only wakes involving the owner or the mind's own schedule may start
  a job; a wake caused only by others cannot.
- **[K-3]** Jobs are bounded: one at a time per mind, a limited number per
  hour and across minds, a turn limit and a timeout that stops the whole
  process group; a job cancelled by the mind or interrupted by shutdown is
  recorded as such and reports nothing.
