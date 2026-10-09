# ngspice as a third simulator engine

Date: 2026-10-08. Branch: `feature/ngspice-engine` (worktrees `_wt-ngspice-backend`,
`_wt-ngspice-frontend`). Not pushed.

## Goal

A campaign can run on ngspice. An Altium netlist (`.nsx`) is translated by the
altium2ngspice converter and simulated by ngspice; a plain SPICE / LTspice-style deck
runs through the same path. ngspice is open source and headless, so it runs on the
server (Linux container or dev box) or on a paired runner.

## Why the registry has to change

Today the netlist's dialect *is* the simulator: `detect_dialect` scores the specs and
"detection wins outright" over the user's choice. That made sense while each dialect had
exactly one engine. ngspice has no dialect of its own: it executes Altium and LTspice
decks. So:

* `DIALECTS` (name -> Dialect) is detected from the netlist, as before. Dialect names stay
  `ltspice` and `altium`, so every `get(detect_dialect(x).name).dialect` call keeps working.
* `SimulatorSpec.accepts` lists the dialects an engine can execute. LTspice accepts
  `ltspice`, Altium accepts `altium`, ngspice accepts both.
* `resolve_simulator(netlist, requested)` decides the engine: the requested simulator if it
  accepts the detected dialect; otherwise the dialect's native simulator, with the same
  mismatch sentence as today. No request -> native simulator (unchanged behaviour).
* The campaign carries the resolved DIALECT separately from the resolved SIMULATOR
  (`_execute` used to derive the dialect from the simulator name).

## Engine (app/services/simulators/ngspice/)

* `altium2ngspice.py`: vendored copy of the converter (source of truth:
  `Downloads/altium2ngspice (2)/altium2ngspice`). Exposes `translate()` (circuit without a
  control block, analyses, report, top-level resolver) and `translate_expr()`.
* `engine.py`: `NgspiceEngine(PerDeckEngine)`.
  * deck -> `translate()` -> own `.control` block: `save` only the base vectors the signals
    need, the deck's own `tran` line, `let a2n_k = <expr>` per signal,
    `write run.raw a2n_0 ...` (binary). Read back with spicelib.
  * currents: R/C `@x[i]`, L/V/E/H/B `#branch` or `@b[i]`, D `@d[id]`, I `@i[current]`,
    G/F `@x[i]` (all verified on ngspice 47). Same set as `can_measure_current`.
  * Altium designators: `i(R1)` resolves to card `RR1` (converter R16 resolver).
  * guards: golden-relative timeout (PerDeckEngine), memory guard on the ngspice process
    (ngspice keeps vectors in memory until `write`, so RSS is the runaway signal, not file size).
  * failures are per deck and explicit: no raw, ERROR lines, missing vectors.
  * discovery: `NGSPICE_PATH` / `NGSPICE` env, a copy bundled next to the frozen runner,
    PATH, common install folders. Version from `ngspice -v`.

## Runner

* `RunnerConfig.ngspice_path`; discovery is registry-driven so ngspice is advertised
  automatically. `RUNNER_VERSION` 1.2.0. Optional bundling of ngspice in the installer.

## Frontend

* Picker already renders the registry. Make the remaining LTspice-only strings generic, show
  which simulator a run resolved to and where it ran.

## Converter fixes carried with this

* Non-ASCII: `µ`/`μ` -> `u`, `Ω` dropped; any other non-ASCII character outside a comment is
  an error naming the line, never a silent `?`.
* Device-current probes for D, I, E, H, B, F, G.

## Tests

* Unit: registry resolution, engine control block, raw parsing, signal mapping.
* E2E with real ngspice: Altium RLC deck campaign through FaultSimulationService.
* Live: backend on :5011 from the worktree, frontend, a real Altium document campaign on
  ngspice; runner process paired to the local backend executing an ngspice job.

## Results (2026-10-08)

Built and verified; nothing committed or pushed.

* Converter: R18 (unit symbols), R04 `.PLOT` form, R08 currents for every two-terminal
  device, R19 exact PSpice VSWITCH/ISWITCH law (incl. models in included libraries).
  75 converter tests, 88/88 example checks. Against the user's stored Altium `PMIC.sdf`:
  9/9 signals PASS (LDO outputs 0.88 uV, was 5.5 mV with the SW band-aid).
* Backend: 36 engine tests, 26 resolution tests; full suite 3,897+ pass, the 14 failures
  are the pre-existing taxonomy row counts (identical on the base checkout).
* Live on localhost (real API, local Mongo, ngspice 47):
  * Altium divider on ngspice, server: 3/3 detected, values match Ohm's law.
  * Same through a real paired runner process (runner 1.2.0): identical results.
  * LTspice divider on ngspice vs LTspice: identical values and verdicts.
  * PMIC Altium document, 44 faults on ngspice: 42 simulated (2 rescued by the Gear retry,
    flagged), 2 explicit failures (R_X6 open does not converge; LDO_2 pin1 runs > 240 s).
* Review fixes applied: completeness check against Tstop and exit code (a truncated run
  can no longer be measured), anchored error patterns (a deck titled "Error ..." ran as
  a failure), server-side includes outside the deck folder refused unless
  NGSPICE_ALLOW_INCLUDES (the runner sets it), absolute workdir, every measure must be
  finite, parameterised `.tran` refused with a reason, reserved vector prefix, any
  per-deck exception stays per deck, memory budget scaled for in-memory vectors.
* Found and fixed on the way: the runner result route dropped `simulator` /
  `simulatorVersion` for every runner job; the current pre-check named LTspice for
  every simulator.

## Open

* Browser check of the new picker: needs a signed-in session on localhost:3002.
* Altium's own switch law in its transition region is unconfirmed (PMIC switches sit
  fully on or off); a DC-sweep netlist run by hand in Altium would settle it.
* One R_X9 runner timeout seen once, not reproducible in 40 direct runs.
* Plan/measurables still detect the dialect with the default, not the requested
  simulator's resolution (only matters for unmarked decks run as Altium).
* Set NGSPICE_PATH to the v47 build on this machine; PATH has an older v46.
