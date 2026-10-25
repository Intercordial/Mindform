# Computer environment

The computer environment gives a mind a real (sandboxed) computer: a container
it operates through actions. It is the "real world" counterpart of the virtual
studio.

```
Computer : ENV = {
  actions: run(command, timeout_s, confirm), read_file(path), write_file(path, content), list_files(path), undo()
}
```

- **[C-1]** All computer actions happen inside a sandbox: an unprivileged,
  capability-less container without network access (unless the operator
  enables it), with memory, CPU, process and time limits, that sees only the
  mind's own workspace. Command output is truncated.
- **[C-2]** File actions are confined to the workspace on the host side too:
  absolute paths outside it, `..` that climbs above it, and symlinks leading
  out of it are refused with a clear error result.
- **[C-3]** Commands that look destructive are refused until the mind repeats
  them with an explicit confirmation; the workspace is snapshotted before such
  a command runs, and `undo` restores the snapshot.
- **[C-4]** Destructive commands are refused outright when no owner perception
  is part of the current wake: content from other minds or strangers can never
  cause one.
- **[C-5]** No environment invokes another environment's actions: messages
  reach the computer only through the mind's own tool calls, and every
  computer action is logged together with the perceptions of the wake that
  caused it.
