# Genome and the design environment

```
Mind   = Kernel(Genome)
Design : (Mind) -> ENV           -- an environment parameterized by the mind it belongs to
commit : Genome -> Mind          -- applied at the next wake boundary
```

The kernel (constitution, harness, trust gate, budget, model routes, keys,
sandbox policy and the operator's available environments) is fixed by the
operator. The genome is the typed, versioned part of the design that the mind
may change itself. Because the design environment is one of the genome's
environments, the power to redesign is itself part of what is redesigned:
`Mind = Kernel(Genome(Mind))`; the kernel pins it so redesign stays reachable.

- **[G-1]** The genome is a typed value: environments added (only from those
  the operator made available) and removed (never the pinned kernel modules
  time, user, self, design), tunables (declared by environments, with bounds),
  the action codec, and the organizer policy. Values outside the kernel's
  bounds are rejected; operator changes to the environment lists still take
  effect under an existing genome.
- **[G-2]** A design change is proposed, type-checked and dry-run (the new
  environment set is composed without starting it and a context is rendered
  with the new organizer; sizes, tools and cache effects are reported) before
  it can be committed. A commit stores a new version (with a copy of the
  organizer policy) and applies at the next wake boundary; any earlier version
  can be restored as a new version.
- **[G-3]** Design commits and rollbacks are refused in wakes caused only by
  others (partners, strangers): the mind redesigns itself on its own
  initiative or with its owner.
- **[G-4]** A committed design that cannot be applied (it does not compose or a
  module fails to start) rolls back automatically to the last applied design,
  and the mind is told why.
- **[G-5]** The genome's stored versions are read-only to the mind's file
  access: the design environment is the only way to change them.
