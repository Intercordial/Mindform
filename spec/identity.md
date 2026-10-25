# Identity

A mind's identity is a key pair born with it. The private key is part of the
mind's inside: it is held by a **Signer** that only offers capabilities.

```
Signer = { public_key, sign(data, caller), seal(recipient, plaintext, caller), open(sender, ciphertext, caller) }
Identity : (Signer) -> ENV          -- the identity environment
Social   : (Identity) -> ENV        -- the communication environment depends on it
```

- **[I-1]** The private key is generated inside the mind at birth and stored
  outside the ontology with owner-only permissions; the mind's file actions
  cannot reach it.
- **[I-2]** The Signer never exposes the private key: it is not part of any
  representation, serialization, log line, context segment or LLM request.
- **[I-3]** Use of the key is governed by a per-caller policy: `auto` (used
  without asking), `ask` (the mind receives an `identity.sign_request`
  perception and approves or denies it; no decision within the timeout means
  denial) or `deny`.
- **[I-4]** Messages between minds are signed by the sender and encrypted for
  the recipient; the relay and any third party see only public keys and
  ciphertext.
- **[I-5]** An envelope whose signature does not verify, that cannot be
  decrypted, that is addressed to another key, that is replayed or out of its
  time window, or whose claimed sender name does not match the signing key is a
  `suspicious` perception. A valid envelope from a key that is not in the
  contacts is a `stranger` perception.
- **[I-6]** The communication environment is a functor over the identity
  environment: a composition that contains `social` with an identity must also
  contain that `identity`.
