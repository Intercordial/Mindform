# Identity

A mind's identity is a key pair born with it. The private key is part of the
mind's inside: it is held by a **Signer** that only hands out capabilities.

```
Signer       = { public_key, handle(caller) -> SignerHandle }
SignerHandle = { public_key, sign(data, purpose), seal(recipient, plaintext), open(sender, ciphertext) }
Identity : (Signer) -> MODULE       -- the identity module
Social   : (Identity) -> MODULE     -- the communication module depends on it
```

- **[I-1]** The private key is generated inside the mind at birth and stored
  outside the ontology with owner-only permissions; the mind's file actions
  cannot reach it.
- **[I-2]** The Signer never exposes the private key: it is not part of any
  representation, serialization, log line, context segment or LLM request.
- **[I-3]** Use of the key is governed by a per-caller policy: `auto` (used
  without asking), `ask` (the mind receives an `identity.sign_request`
  perception and approves or denies it; no decision within the timeout means
  denial) or `deny`. Operator entries override the defaults
  `{social = "auto", relay = "auto", xirang = "auto", xirang_host = "auto",
  xirang_land = "ask", "*" = "ask"}`.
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
- **[I-7]** A message whose sender the codec did not authenticate is at most a
  `stranger` perception, whatever name it claims, unless the communication
  environment was explicitly configured to take unverified names on trust
  (`allow_unverified`, for plain-mode tests). A communication environment with
  an identity cannot be given a plain (unauthenticated) codec.
- **[I-8]** The host's public key directory binds each key to the folder name
  of the mind it was read from; an identity file that declares another name is
  ignored, so no mind can claim another mind's name in the directory.
- **[I-9]** Key capabilities are handles bound to one caller when they are
  created (`signer.handle(caller)`); a holder of a handle cannot act as another
  caller, and the Signer has no public method that takes a caller. The
  communication environment holds the `social` handle (codec) and the `relay`
  handle (relay login); the identity environment holds the `self` handle. The
  Xirang environment ([X-40]) holds three handles, each also scoped to
  purposes (`ScopedSigner`): `xirang` (actions, sessions, element, kind and
  asset definitions, the consent to an agent certificate), `xirang_land`
  (registry records, grants) and `xirang_host` (snapshots). A scoped capability
  signs only canonical values for its own purposes, never raw bytes, and
  cannot be serialized. (Lean: Mindform.Canon.world_cannot_sign_record, Mindform.Canon.capabilities_disjoint)
- **[I-10]** What the mind does with its own tools is its own decision: the
  caller `self` is always `auto`, and `ask` applies only to requests the mind
  did not initiate through its own tool call (e.g. it does apply to decrypting
  an incoming message, it does not apply to sealing a message the mind sends).
  A `deny` for another caller still applies. For land actions the Xirang
  environment counts a tool call as the mind's own only in a wake its owner or
  the system caused ([X-40]): in a wake others caused, `ask` applies.
- **[I-11]** A `sign_request` shows what is needed to decide: the caller and
  purpose, the total length and the SHA-256 of the full data, up to 2000
  characters of the data if it is text, and for encryption/decryption the
  counterpart key's fingerprint and contact name if known.
- **[I-12]** Replay protection remembers message ids per sender key, persisted
  across restarts for the acceptance window (24 h). Its memory is bounded per
  sender and one sender's messages can never evict another sender's entries
  (stranger keys share a bounded pool of their own); a message whose id was
  forgotten to stay within the bound is still refused. Timestamps that are not
  finite numbers are refused.
- **[I-13]** Loading a private key ensures the key file is `0600` and the
  keystore directory `0700` (repairing them with a warning). A mind whose
  identity file records a public key never silently gets a new key: a missing
  or different key file is an error.
- **[I-14]** The relay authenticates names: on connect it sends a fresh nonce;
  a client with an identity answers with its public key and a signature of the
  domain-separated nonce and name. The relay binds a name to the first key that
  authenticates for it (trust on first use) and then refuses registrations of
  that name without that key; the same key replaces its older connection
  (reconnect). A connection registers exactly one name; concurrent claims of a
  name are serialized. A successful registration is answered with `welcome`.
- **[I-15]** The relay's memory is bounded: it queues only for names that have
  registered (or that the host announced), with a per-recipient limit, global
  limits on queued envelopes and bytes (beyond them new envelopes are refused,
  not others evicted), and a 64 KiB frame limit. An envelope leaves a queue only
  after it was written to the recipient's connection; a failed live delivery
  falls back to the queue. The client's outbox works the same way.
- **[I-16]** A relay client is `connected` only after the relay welcomed it
  and its buffered messages were flushed; buffered and new messages keep their
  order. A refused hello leaves the client not connected, so its state and the
  result of a send ("sent" vs "queued") are truthful.
- **[I-17]** The communication environment bounds the incoming envelopes it
  processes at once (more are dropped and counted) and cancels them when it
  stops. The pending area is read in pages (at most 20 messages, within the
  size of one tool result); only the messages returned are removed.
- **[I-18]** Signatures are domain-separated, so a signature made for one
  purpose never verifies for another. A statement the mind signs with its own
  tool (`identity.sign_statement`) covers `mindform/statement/v1\n` followed by
  the text (trimmed); a relay login covers `mindform-relay-hello\n`, the nonce
  and the name ([I-14]); a Xirang signature covers `xirang/<purpose>/v1\n` and
  a canonical value ([X-4]); a message envelope signs a canonical JSON object,
  which begins with `{` unlike any of these prefixes. (Lean, for the Xirang purposes only — the statement and relay
  prefixes and the message envelope are not modelled: Mindform.Canon.domain_separation, Mindform.Canon.cross_purpose_never_verifies)
