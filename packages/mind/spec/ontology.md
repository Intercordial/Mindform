# Ontology

A mind's **ontology** is the set of its own files. It is the substrate of the
mind's persistence; what the mind *is* at a given wake is the context the
organizer synthesizes from it.

```
ontology/
  self/identity.toml     fixed identity record (read-only)
  self/soul.md           voice and character
  self/charter.md        operating principles
  self/mood.md           current mood
  self/secret.md         private interior
  memory/MEMORY.md       one-line-per-note index
  memory/notes/*.md      notes (frontmatter: name, description, type)
  memory/episodic/YYYY/MM/YYYY-MM-DD.md   diary
  organizer.toml         the context organizer policy (see organizer.md)
```

Operator configuration (which environments, which models, rate limits) lives
outside the ontology (`mind.toml`) and is not accessible to the mind.

- **[N-1]** The mind's file actions are confined to its ontology: a path that
  resolves outside of it (including through `..`) is rejected with an error.
- **[N-2]** `self/identity.toml` is read-only to the mind. Everything else in the
  ontology, including `organizer.toml`, may be edited by the mind.
- **[N-3]** The framework constitution is not part of the ontology: the mind
  cannot modify it, and it is always the first segment of every context. (The
  mind's own principles live in the mutable `self/charter.md`.)
- **[N-4]** Ontology changes take effect at the next wake, without a restart,
  because the context is re-synthesized from the files at every wake.
- **[N-5]** A mind is born from a prefab: the prefab's ontology is copied and
  `identity.toml` is rendered once. Birth never overwrites an existing mind
  unless explicitly forced.
