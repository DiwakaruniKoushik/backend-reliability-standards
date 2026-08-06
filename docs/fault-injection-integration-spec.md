# Fault injection for Reliability Standards — integration spec

**Date:** 2026-08-05
**Status:** draft for review
**Scope:** bring FaultLab's SPICE fault-injection capability into the SLIKWORKS
Reliability Standards module, executing LTspice on the user's own machine.

Every claim below marked ✅ was verified against the code or the live preview
database. Claims marked ⚠️ are assumptions that still need confirming.

---

## 1. What we are building

The user already uploads a SPICE netlist, gets a component BOM, and gets each
component's failure rate split into IEC 61709 Annex A failure modes. This adds
the next step:

> For the failure modes that can be represented in a circuit, inject each one
> into the netlist, simulate it in LTspice alongside an unfaulted (golden) run,
> measure voltages and currents, and report which faults are detectable.

Because each mode already carries its apportioned failure rate, the result is
not just "N of M faults detected" but a **failure-rate-weighted diagnostic
coverage** — the figure a safety case actually needs.

Execution happens on the **user's own Windows/macOS machine**, because LTspice
is a native binary that cannot run on Railway's Linux containers and cannot be
redistributed.

---

## 2. What already exists (verified)

### 2.1 In SLIKWORKS

✅ **Real SPICE netlists are accepted.** `Phase1Base.tsx:1233` accepts
`.net, .cir, .sp, .txt`; `netlist_parser.py:606` parses with
`spicelib.SpiceEditor`. This is not a BOM file format — it is a SPICE deck.

✅ **The failure-mode tables are already implemented, and are a superset of
FaultLab's.** `engine/stages/modes/iec61709_failuremode.py` (1,227 lines)
implements IEC 61709 Annex A. Mode keys are byte-identical to FaultLab's
mechanism ids — `fixed_to_0`, `fixed_to_1`, `open_circuit`, `short_circuit`,
`forward_leakage_current_drift`, `short_circuit_forward_degradation`,
`short_circuit_reverse_degradation`, `coupling_failure`, `broken_fibre`,
`diode_failure` — and it goes far wider (A.6 capacitors, A.7 relays/resistors,
switches, fuses, displays, crystals, microwave). **50 distinct mode keys.**

✅ **Each mode already carries its failure rate.** `engine/types.py:112`:

```python
@dataclass(frozen=True)
class FailureMode:
    mode: str          # stable machine key
    label: str
    percent: float     # share of total failure rate
    lambda_mode: float # percent/100 * lambda_op, in FIT
```

✅ **The Annex A group is already resolved and stored.**
`iec61709_failuremode.py` writes into `modes_detail`:

```python
detail = {"status": "computed", "component": list(key),
          "mode_group": group, "table": table_id, "environment": environment}
```

`mode_group` (e.g. `a2_thyristor`, `a1_ic_digital_e2_e3`) is **exactly**
FaultLab's `part_class` identifier. The mapping layer this spec needs is
therefore mostly a lookup, not a classification problem.

✅ **A human confirmation step already exists.** `mapping_confirmed` on the
component envelope, with `MappingReview.tsx` as its UI. Its docstring is
explicit that a confirmation records human review without changing inputs.

✅ **Node extraction is a solved problem in-platform.** The FMEDA backend's
parser (`slikworks-fmeda-backend/app/services/netlist_parser.py:60`) already
produces `ParsedComponent.nodes: List[str]` via `get_component_nodes()`, using
the same spicelib. The reliability-standards parser simply does not capture it.

### 2.2 In FaultLab

✅ Fault injection, LTspice execution, measurement, classification, and a
paired desktop runner — all built and tested (464 tests, incl. 31 LTspice
end-to-end and a runner e2e covering pairing → dispatch → headless execution →
result upload).

---

## 3. What is missing

### 3.1 Netlist retention — RESOLVED by commit `38db38a`

This was the blocking gap when this spec was first drafted. It is now closed.

✅ `38db38a "Added netlist upload to database"` adds a `netlist_imports`
collection (`models/netlist_import.py`, `repositories/netlist_import_repo.py`)
storing the **original decoded text** plus provenance:

```
content, contentSha256 (of RAW bytes, pre-decode), encoding, sizeBytes,
importedBy, statistics, skipped, warnings, createdComponentIds, duplicateOf
```

with `create / get / list_by_document / get_latest_by_document / find_by_hash /
delete_by_document`, and idempotent startup indexes in `db.py`.

Three design choices there are better than what this spec originally proposed
and are adopted wholesale:

- **A separate collection, not a document field.** Phase 1/2/3 refetch the
  document on nearly every render; embedding the text would make every read
  carry a payload nobody looks at. It also lets one document accumulate several
  imports.
- **Original text, not preprocessed.** `_preprocess` is deterministic, so the
  cleaned form is re-derivable; storing both doubles the payload for nothing.
- **Hash of raw bytes before decoding**, so the same file hashes identically
  regardless of which decode path ran. `find_by_hash` + `duplicateOf` means
  re-uploading the same file is already detected rather than silently producing a
  second set of rows.

Still true: **existing documents cannot be simulated.** The 97 components in
preview predate this commit, so their netlists were never stored. Accepted — a
document with no import record simply has no simulation available.

### 3.2 Only element parsing is validated

✅ The sole check is `netlist_parser.py:608`:

```python
names = editor.get_components()
if not names:
    raise NetlistParseError("No components found in netlist...")
```

Nothing verifies a stimulus source, a `.tran` directive, resolvable models, or
reachable `.include`/`.lib` files. **A netlist can parse perfectly and be
completely unsimulatable.** Simulability must be established separately, by
running the golden.

### 3.3 Also absent

- Pin *roles* in the taxonomy (`taxonomy.py` is keyed on the
  `(component_class, technology, subtype)` triple only — no terminal data).
- Any measurement specification — nothing says which nodes or device currents
  to measure.
- Any simulation/fault types in the frontend (`types/reliabilityStandards.ts`
  contains none).
- Runner/pairing infrastructure.

---

## 4. Architecture

### 4.1 Split of responsibilities — server injects, agent only simulates

This deliberately **differs from FaultLab**, whose agent embeds the whole engine
(`jobrunner.execute_job` calls `run_campaign_full`).

| Concern | Server (Railway) | Agent (user machine) |
|---|---|---|
| Netlist storage, fault expansion, **injection** | ✅ | |
| Classification, golden comparison, λ-weighting | ✅ | |
| Run LTspice headless, parse `.raw`, extract scalars | | ✅ |

**Rationale.** Injection rules churn; LTspice invocation does not. Four bugs
were fixed in FaultLab's injection/measurement layer in a single session
(2026-08-04) — under FaultLab's split, each is a new installer shipped to every
customer. Keeping domain logic server-side means those are server deploys.

The wire cost is trivial: the server sends N already-faulted decks rather than
one netlist plus specs — roughly 5 KB each, so a 50-fault campaign is ~250 KB.

The agent returns **measured scalars, not raw waveforms**. Raw files are
megabytes each; the scalars are a few hundred bytes. Waveform capture for
visualisation is deferred (§9).

### 4.2 Why a paired agent rather than anything else

The agent makes **only outbound calls** — it long-polls the server. No inbound
ports, no firewall changes, no static IP on the user's laptop. This is what
makes it installable on a customer machine without IT involvement.

Alternatives considered and rejected:

- **Browser → `localhost` agent.** No server queue needed, but the netlist
  already transits the server for parsing so there is no privacy gain, and
  Chrome's Private Network Access restrictions on public→private requests are an
  actively changing constraint to build on.
- **Windows VM running LTspice server-side.** Removes the agent and the user
  install entirely, and works with the browser closed. Rejected for now on cost
  and on LTspice's licence terms for hosted/multi-user deployment ⚠️ (unverified
  — worth reading before ruling it out permanently). Remains the escape hatch if
  agent onboarding proves too heavy.

### 4.3 Module layout

```
app/engine/injection/          pure netlist-edit rules — no I/O, unit-testable
  rules.py                     port of faultlab/faults/rules.py
  cards.py, inventory.py       card/node/model location
  sanitize.py, normalize.py    deck hygiene
app/services/fault_sim_service.py    campaign orchestration
app/services/simulators/             dispatch seam (agent today, VM later)
app/models/fault_simulation.py       request/result contracts
app/repositories/fault_run_repo.py
app/api/v1/fault_simulation.py
```

Keeping injection pure matches the existing engine philosophy (`engine/types.py`
is explicit that stages are pure and family-blind) and lets the rules be tested
without a simulator — which is how FaultLab's 26 rule tests run.

---

## 5. What carries over from FaultLab

| Module | Lines | Disposition |
|---|---|---|
| `faults/rules.py` | 369 | **Port.** The injection primitives |
| `parser/cards.py`, `inventory.py`, `sanitize.py`, `normalize.py` | 229 | **Port.** rules.py's dependencies |
| `engine/measure.py` | 118 | **Port** (to the agent) |
| `engine/classify.py` | 104 | **Port** (server) |
| `engine/ltspice_raw.py` | 66 | **Port** (to the agent) |
| `engine/runlist.py` | 16 | **Port.** Deterministic run ids |
| `engine/campaign.py` | 193 | **Adapt.** Orchestration, minus FaultLab's caching |
| `engine/drivers/ltspice.py` | 224 | **Adapt.** Split: deck prep server-side, execution agent-side |
| `faults/partclass.py` | 314 | **Do not port.** Superseded by `iec61709_failuremode.py` |
| `faults/catalog.py` | 305 | **Do not port**, except two concepts: sweep expansion and the `Excluded` record |
| `engine/artifacts.py`, `cache.py`, `parser/resolve.py` | — | **Later.** `resolve.py` becomes necessary for vendor `.include` libraries (§8.4) |

---

## 6. Data model changes

### 6.1 Netlist retention — already done

See §3.1. `netlist_imports` exists; `get_latest_by_document(document_id)` is the
accessor injection needs. No further work.

### 6.2 Nodes and refdes are DERIVABLE — no component-model change needed

The original draft of this spec proposed persisting `nodes` on each component
and adding an immutable `refdes` field. **Storing the netlist makes both
unnecessary**, which is the main consequence of `38db38a` for this work.

At injection time:

```
netlist_imports.get_latest_by_document(doc)  →  content
FaultLab cards.py / inventory.py             →  build_inventory(content)
                                             →  Component(designator, type, nodes, model, …)
join to reliability components on  component.name == designator
```

`build_inventory` already yields designator, element type, nodes, and model name
for every top-level card. So the netlist remains the single source of truth for
topology, nothing is duplicated into the component rows, and nothing can drift
out of sync with the circuit.

This also means the reliability-standards **parser and component model are not
modified at all** — see §11.1.

⚠️ **One residual risk.** The join is `component.name == refdes`, and
`ComponentUpdate.name` permits free-text renaming. A renamed row silently stops
matching its netlist element. Two options, decision required:

- **(a) No schema change.** Detect the mismatch at injection time and report the
  row as excluded ("no netlist element named X"). Costs nothing, fails visibly.
- **(b) Add an immutable `refdes`** populated at parse time, leaving `name` as
  the display label. More robust, but touches the component model — the one
  thing §11.1 otherwise avoids.

Recommend **(a) for Phase 1**: it is free, it fails loudly rather than silently,
and it defers the model change until there is evidence renaming actually happens.

### 6.3 New collections

```
sim_runners:  { _id, userId, hostname, tokenHash, capabilities, createdAt, lastSeen }
sim_jobs:     { _id, documentId, projectId, userId, runnerId, state,
                decks[], progress{done,total}, results[], error, createdAt, updatedAt }
```

Precedent exists: `fta_jobs`, `generation_jobs`, `verification_jobs`.

---

## 7. The mapping layer

### 7.1 Mode → injection

For each computed component:

```
component.breakdown.modes_detail.mode_group   →  injection recipe
component.breakdown.modes[].mode              →  which recipe entry
component.nodes                               →  which terminals
```

Because `mode_group` is already the Annex A group id, the recipe table is keyed
directly on it. FaultLab's `partclass.py` becomes the *seed data* for this table
rather than being ported as code.

### 7.2 Most modes are not injectable, and that must be explicit

SLIKWORKS emits **50 distinct mode keys**; FaultLab implements **12
mechanisms**. Groups such as `display_lcd_vfd`, `saw_vco`, `attenuator_fixed`,
`splitter_combiner`, `fuse`, `surge_arrester`, `crystal_oscillator` have no
circuit-level representation at all.

**The injectable set is the minority.** Every non-injectable mode must be
recorded with a reason — never silently dropped — because coverage is computed
over λ, and dropping modes from the denominator inflates it. FaultLab's
`Excluded` record is the right shape:

```
{ component, mode, mode_group, lambda_mode, reason }
```

with reasons distinguishing *not representable in SPICE*, *no netlist element
for this component*, and *component not confirmed*.

### 7.3 Coverage arithmetic

```
DC = Σ(λ_mode · detected) / Σ(λ_mode over ALL modes, including excluded)
```

Reporting the excluded λ share alongside the figure is mandatory — a coverage
number computed only over simulatable modes is meaningless.

---

## 8. Risks

### 8.1 Classification uncertainty feeding injection — highest

`ParsedComponent.family_source` is `"deterministic" | "llm" | "unresolved"`,
with a `needs_review` flag. An LLM-derived classification is acceptable for a
failure *rate* (a wrong family gives a wrong λ that a human reviews). It is
worse for injection: a part mis-classified as a thyristor gets the A.2 table,
gets a short injected across the wrong terminals, simulates cleanly, and returns
confident nonsense.

**Mitigation:** gate simulation on `mapping_confirmed`. The field and its review
UI already exist. Unconfirmed rows are excluded with a reason, not simulated.

### 8.2 Simulability is unknown and unmeasurable today

No netlist survives in the database, so the parses-vs-simulates gap cannot be
measured retroactively. The golden run is the only real test.

**Mitigation:** run the golden first, as a distinct step with its own status. A
failed golden must report *"this netlist does not simulate"* and stop — never
proceed to faults, whose results would be uninterpretable.

### 8.3 Silent wrong answers

The dominant failure mode in this domain is a run that succeeds with a wrong
number. Four such bugs were found in FaultLab on 2026-08-04:

- `@R1[i]` (ngspice syntax) → LTspice syntax error → reported as non-convergent
  → classified as a **detected fault** → coverage inflated.
- `.save V(a,b)` → accepted by LTspice but stored as two separate vectors → the
  requested signal silently vanished → coverage deflated.
- LTspice relaxing its tolerance to converge, reported as success, log discarded.

**Mitigation:** carry the simulator's own log warnings through to the result
(FaultLab now does), and treat a *measurement* failure as distinct from a
*detected fault*. They are opposite meanings and must never share a code path.

### 8.4 Vendor model libraries

Real circuits `.include` vendor files; encrypted ones must arrive byte-for-byte
or LTspice cannot decrypt them. Deferred to a later phase — Phase 1 requires
self-contained netlists and rejects unresolvable includes at upload with a clear
message.

### 8.5 Runtime characteristics

LTspice is deliberately run **one campaign at a time** (FaultLab pins
`MAX_PARALLEL = 1`: LTspice already multithreads a single run across all cores,
so concurrency only oversubscribes the CPU). A 50-fault campaign is 51
sequential runs — about a minute on small circuits, potentially hours on a real
one. Faults also cause *runaways*, where the adaptive timestep spirals and the
`.raw` balloons; both a size cap and a golden-relative timeout are required.

The laptop will sleep, close, and lose network mid-campaign. Jobs must be
resumable or explicitly failed, never silently lost.

### 8.6 Multi-tenancy is a security boundary

FaultLab is effectively single-tenant. Here a job carries a customer's circuit
IP. A runner must be bound to a Supabase user at pairing; dispatch must verify
the requester owns the runner **and** has access to the project. This check does
not exist in FaultLab and is the most important thing to get right.

---

## 9. Out of scope for Phase 1

- Waveform visualisation (agent returns scalars only; raw capture is a later
  addition).
- Vendor `.include`/`.lib` resolution (§8.4).
- Multi-terminal semantic injection on subcircuits — Phase 1 covers two-terminal
  parts and per-pin stuck-at on ICs, where terminal order is either conventional
  or enumerable from the `.subckt` line.
- Retrofitting existing documents (they have no netlist).
- Parameter sweeps for degradation modes (single-point injection first).

---

## 10. Phasing

**Phase 0 — de-risk.** Take one netlist now stored in `netlist_imports` and
establish whether it simulates headlessly at all. This is now *much* cheaper
than when first written: real uploads are being retained, so a stored import can
be pulled straight out of the collection and run through LTspice. Nothing else
is worth building until that is known. *No code beyond a throwaway script.*

**Phase 1 — injection, no execution.** Port the injection rules, build the
`mode_group` → recipe table, join components to the stored netlist via
`build_inventory`, and expose "preview the faulted netlist for this mode".
Fully testable server-side with no agent and no simulator. Delivers the
`Excluded` report and the λ-weighted denominator immediately.

Retention is no longer part of Phase 1 — `38db38a` did it.

**Phase 2 — pairing + agent.** Runner collections, pairing endpoints, long-poll
dispatch, thin agent, installer.

**Phase 3 — results + UI.** Golden-vs-fault comparison, coverage, the Phase 4
frontend.

Phase 1 is independently valuable: it produces the exclusion report and the
weighted denominator, which are useful even with no simulator attached.

---

## 11. Blast radius on existing code

### 11.1 The calculation engine is untouched

**Zero changes** to any of:

```
app/engine/          families/, stages/, taxonomy.py, stress_factors.py,
                     core.py, registry.py, ports.py, types.py, constants.py
app/services/        failure_rate_service.py, failure_modes_service.py
app/models/          failure_rate.py, reliability_component.py,
                     reliability_document.py
app/repositories/    reliability_component_repo.py, reliability_document_repo.py
app/services/        netlist_parser.py
```

The three-norm model, the family plugins, the Annex A split and the parser all
stay exactly as they are. Fault injection **reads** their output
(`breakdown.modes`, `modes_detail.mode_group`, `component.name`) and never
writes to it.

This is only true because the netlist is now stored: with the circuit available,
topology is re-derivable and nothing has to be added to the component rows
(§6.2).

### 11.2 What is genuinely new

```
app/engine/injection/                  ported injection rules (pure, no I/O)
app/services/fault_sim_service.py
app/services/simulators/
app/models/fault_simulation.py
app/repositories/fault_run_repo.py
app/api/v1/fault_simulation.py
collections: sim_runners, sim_jobs
```

### 11.3 The only edits to existing files

1. `app/main.py` — `include_router(fault_simulation.router, ...)`, one line.
2. `app/db.py` — index specs for the two new collections, following the pattern
   `38db38a` established for `netlist_imports`.

Both are additive. Nothing existing changes behaviour.

**So: yes — this is a layer on top, not a modification of the core.** The one
place that could have forced a core change (persisting topology on components)
is avoided by the netlist commit. The only open question that could reintroduce
one is the refdes-rename risk in §6.2, and the recommended answer there also
avoids it.

---

## 12. Open questions

1. **Does FaultLab remain a separate product?** If it stays, using it as a
   simulation service is materially less work than porting. If it is becoming
   the engine for SLIKWORKS, this spec is the right shape.
2. ~~Inline netlist or GridFS~~ — **resolved by `38db38a`**: separate
   `netlist_imports` collection.
3. **Refdes renaming** (§6.2) — accept detect-and-exclude, or add an immutable
   `refdes`? Recommendation is the former for Phase 1.
4. **LTspice licence terms for hosted use** — determines whether the Windows-VM
   option ever comes back (§4.2).
5. **Measurement specification** — who chooses what to measure? Options: a
   user-picked node/device list, an inferred set (supply rails plus outputs), or
   a required `.meas`-style declaration in the netlist. This is unresolved and
   blocks Phase 3.
6. **Which import does a simulation run against?** A document can now accumulate
   several imports. `get_latest_by_document` is the obvious default, but a
   completed simulation should probably pin the `netlistImportId` it ran against
   so a later re-upload does not silently invalidate stored results.
