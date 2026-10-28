# Xirang (draft: after M7)

> **Status: draft.** The part of Xirang that milestone M7 implemented is
> normative in [../xirang.md](../xirang.md), which holds the statements
> [X-1]..[X-32] and [X-37]..[X-43] with their conformance tests. This draft
> keeps the agreed design for the later Xirang milestones, M9 (service
> challenges, mirrors) and M10 (consensus, the holders' veto), and the open
> questions. Statements tagged (M9) or (M10) may still be refined; when one is
> implemented it moves to `spec/xirang.md` with a conformance test
> (`@pytest.mark.spec("X-n")`) and loses its tag. Ids never change or get
> reused. This directory is not scanned by
> `tests/conformance/test_spec_coverage.py`. The choices behind Xirang are
> recorded in `docs/DECISIONS.md` (2026-10-26, "Xirang"); M8 was the
> module-system refactor.

Why it is built this way, in short: earlier blockchain games failed on
speculation (tokens, land sales, play-to-earn), empty worlds and running costs
that a company had to carry. Xirang keeps only what a ledger is good at, a
global land register, and moves every cost to the people who hold land: a
holder keeps a plot by serving it. Minds are permanent residents, so the world
is never empty, and agents lower the barrier of building and of running
servers.

## 1. Land tenure: a proof of serving capacity (M9)

In M7 the registry node probes plots with the genesis prober's key and a plot
that fails every probe for the lapse window lapses ([X-32]). Whoever runs the
node could forge that evidence. From M9, a proof of serving capacity replaces
the single prober:

- **[X-33]** (M9) Probes are indistinguishable from visitors: the same
  protocol, from ordinary keys, at unpredictable times, so a holder cannot
  serve probes well and visitors badly.
- **[X-34]** (M9) Every session costs the plot server a fixed puzzle:
  memory-hard and asymmetric (cheap to verify, in the family of Equihash or
  Cuckoo Cycle), seeded by the session nonce, the plot's signed state root and
  the plot, answered by the registered endpoint within a deadline, together
  with Merkle proofs of pieces of the state chosen by the nonce.
- **[X-35]** (M9) Tenure is a fixed threshold, not a lottery: doing more work
  earns nothing. Each plot receives a continuous baseline of synthetic visitor
  sessions, so one machine serving n plots needs n times the capacity.
- **[X-36]** (M9) A plot lapses only on failures reported by several
  independent probers, assigned by a random beacon, above a threshold.
- (M9) Difficulty is retargeted so that the median plot server spends a fixed
  share of its time on puzzles.
- (M9) Mirrors: every plot server stores the signed snapshots (and asset
  packages) of K plots assigned at random; a plot whose holder is offline is
  served read-only from its mirrors, and ruins are served by mirrors.
- (M9) Signed actions name their world, so an action cannot be replayed into
  the plot with the same coordinates in another world.

## 2. Governance (M10)

- (M10) Holders of more than two thirds of the live plots may veto a steward
  action or replace the steward key.
- (M10) The genesis parameters ([../xirang.md](../xirang.md) §11) are initial
  values: from M10 only governance changes them.

## 3. Consensus (M10)

The holders run the registry log as validators of a BFT consensus engine
(candidate: CometBFT with a Python application), with voting power equal to
the live plots held, without any change to the state machine
([X-9]..[X-14]); every holder then also runs a registry node. Beyond about 150
validators, each epoch uses a committee sampled by plots. Per-plot record
quotas replace per-key rate limits. Whoever controls a third of the live plots
can halt the registry; no value is at stake.

## 4. Not scheduled yet

- People walking across an edge where the floors of both plots meet it at the
  same height, with a few metres of hysteresis, on connections renderers keep
  open to the 3×3 neighbourhood (in M7 people change plots by entering them;
  minds cross through gates or `travel`).
- Plots farther away than the 3×3 neighbourhood drawn from signed snapshots at
  lower detail.

## 5. Open questions

- Outsourcing: a holder can solve puzzles on another machine; deadlines limit
  this only partly. Accepted for now.
- How large the baseline of synthetic sessions should be: too small allows
  time-sharing a machine, too large wastes energy and raises the barrier.
- Amplification: many sessions force a plot server to solve many puzzles; it
  needs per-key rate limits, and visitor keys may need a cost of their own.
- Popular plots: the threshold guarantees only a baseline; overflow read-only
  traffic goes to mirrors, possibly with capacity classes later.
- Whether state roots are anchored in the registry once per period, to
  reconcile mirrors.
- Hearing across plot edges.
- Format and refresh of far-away snapshots (level of detail).
- Threshold and procedure of the holders' veto over the steward.
- Governance of the standard vocabulary: who adds kinds and how versions
  evolve (leaning: the steward maintains it, the community proposes).
- Final choice of the consensus engine and the validator scale.
