# Genome and the design module

```
Mind   = Kernel(Genome)
Design : (Mind) -> MODULE        -- a module parameterized by the mind it belongs to
commit : Genome -> Mind          -- applied at the next wake boundary
```

The kernel (constitution, harness, trust gate, budget, model routes, keys,
sandbox policy, the operator's available modules, and the context organizer
as the module `context` [E-11]) is fixed by the operator. The genome is the
typed, versioned part of the design that the mind may change itself. Because
the design module is one of the genome's modules, the power to redesign is
itself part of what is redesigned: `Mind = Kernel(Genome(Mind))`; the kernel
pins it so redesign stays reachable.

- **[G-1]** The genome is a typed value: modules added (only from those the
  operator made available) and removed (never the pinned kernel modules time,
  user, self, design, nor the kernel's own `context` module), tunables
  (declared by modules, with bounds), and the organizer policy (the action
  codec is always meta and not part of the design). Values outside the kernel's bounds are rejected; operator changes
  to the module lists still take effect under an existing genome.
- **[G-2]** A design change is proposed, type-checked and dry-run (the new
  module set is composed without starting it and a context is rendered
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
  access: the design module is the only way to change them.
