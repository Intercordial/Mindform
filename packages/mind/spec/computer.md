# Computer environment

The computer environment gives a mind a real (sandboxed) computer: a container
it operates through actions. It is the "real world" counterpart of the virtual
world (Xirang).

```
Computer : ENV = {
  actions: run(command, timeout_s, confirm), read_file(path), write_file(path, content), list_files(path), undo()
}
```

- **[C-1]** All computer actions happen inside a sandbox: an unprivileged,
  capability-less container without network access (unless the operator
  enables it), with memory, CPU, process and time limits, that sees only the
  mind's own workspace. Command output is truncated.
- **[C-2]** Paths outside the workspace (absolute paths elsewhere, `..` that
  climbs above it) are refused with a clear error result, and every file
  action is executed inside the sandbox, so links are resolved by the sandbox
  and the host never follows a link the sandboxed code planted. Commands
  leave no processes running.
- **[C-3]** Before the first change of every wake the workspace is
  snapshotted; `undo` restores the state before that wake. Commands that look
  destructive (a heuristic) additionally run only after a warning and an
  explicit confirmation.
- **[C-4]** Changes (commands, writes, undo) are refused in a wake that has no
  owner and no system perception, i.e. one caused only by other minds or
  strangers; destructive commands also need the owner present. Content from
  others can therefore never make the computer change anything.
- **[C-5]** No environment invokes another environment's actions: messages
  reach the computer only through the mind's own tool calls, and every
  computer action is logged together with the perceptions of the wake that
  caused it.
