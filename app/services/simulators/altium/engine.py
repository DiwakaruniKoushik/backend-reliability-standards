# app/services/simulators/altium/engine.py
"""Run a whole fault campaign in one Altium session, then measure it.

ONE MEASUREMENT IMPLEMENTATION, TWO SIMULATORS
    A deck's `.sdf` is turned into a `SimResult` with `measure_signal` and
    `decimate` imported from `ltspice.py`, not reimplemented here. Both engines
    therefore compute `dc`/`pp`/`rms` and the plotted envelope identically, so a
    coverage verdict can never depend on which one ran a given fault.

NOT A PerDeckEngine
    LTspice pays a process launch per deck; Altium pays a ~30s GUI startup
    once and amortises it over the whole campaign (see batch.py's module
    docstring). `run_campaign` is therefore implemented directly: every deck's
    netlist is written to `workdir` up front, `simulate_batch` drives one
    Altium session through all of them, and only afterwards does this module
    read each deck's `.sdf`.

FAILURES ARE EXPLICIT, NEVER A SILENT EMPTY RESULT
    A deck with no `.sdf`, or whose `.sdf` is missing a requested wave or
    carries it with no data points, becomes `SimResult("failed", error=...)`.
    Downstream, "measured nothing" would read as "fault not detected" -- the
    worst failure this system can have, because it inflates the very coverage
    number this service exists to report. A failure is also always PER DECK:
    nothing one deck's results do can stop the rest of the campaign.

DEVICE CURRENTS WORK -- THE EARLIER "UNSUPPORTED" FINDING WAS A NAMING BUG
    This module used to declare device currents unmeasurable: four probe
    syntaxes (`I(RR1)`, `I(CC1)`, `I(VVin)`, `@RR1[i]`) and a 0 V sense source
    were tried against a real Altium simulation, and every one returned no
    wave while the deck itself reported success. That finding was wrong, not
    Altium's limitation -- every probe was written with the CARD name
    (`RR1`), but Altium's `.PROBE` directives take the SCHEMATIC designator
    (`R1`); Altium doubles the device letter only on the element card, never
    in the probe it accepts. Altium's own exporter proves it: a real export
    pairs the card `RR1 A B 1k TC1=0 TC2=0` with the probe
    `.PROBE {i(R1)} =PLOT(1) =AXIS(2) =UNITS(A)`. Re-run with the schematic
    name: `.PROBE {i(R1)}` / `.PROBE {i(R2)}` returned waves
    `['i(r1)', 'i(r2)', 'time', 'v(mid)']`. Currents are measured like any
    other signal -- `request_outputs` (altium_dialect.py) emits the probe
    under `to_schematic(device)`, and `_measure` below resolves the `.sdf`
    wave under both the schematic and card name so a caller can pass either.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

import numpy as np

from app.models.fault_simulation import MeasurementSignal
from app.services.simulators.altium.batch import DeckResult, simulate_batch
from app.services.simulators.altium.driver import (
    AltiumDriver,
    _kill_new,
    _x2_pids,
    find_altium,
)
from app.services.simulators.altium.sdf import SdfError, read_sdf
from app.services.simulators.base import (
    Dialect,
    EngineCapabilities,
    SimResult,
    SimulatorUnavailable,
    file_version,
)
from app.services.simulators.dialects.altium_dialect import AltiumDialect, current_names
from app.services.simulators.ltspice import decimate, measure_signal

#: Same measurement params LTspice reports -- kept in sync by hand rather than
#: imported, because it is a small list of names, not the arithmetic; the
#: arithmetic itself (measure_signal) is what must not be duplicated.
PARAMS = ["dc", "pp", "rms"]

class AltiumEngine:
    """Drives Altium through `batch.simulate_batch` for a whole campaign."""

    name = "altium"

    #: A GUI singleton driven through the foreground window (exclusive=True):
    #: two campaigns at once on one machine would fight over focus. Needs an
    #: interactive desktop session (headless=False) -- there is no batch mode.
    capabilities = EngineCapabilities(
        signal_kinds=frozenset({"v", "vdiff", "i"}),
        analyses=frozenset({"tran"}),
        exclusive=True,
        headless=False,
        #: Empty today -- device currents (the only kind that ever needed an
        #: entry) are measurable once probed under the schematic designator
        #: (see the module docstring). Kept, not deleted: the mechanism is
        #: still how a future unsupported kind would explain itself.
        unsupported_reason={},
        op_point=True,
    )

    def __init__(self, exe: Optional[str] = None, work_root: Optional[Path] = None,
                 dialect: Optional[Dialect] = None):
        self.exe = exe or find_altium()
        self._work_root = work_root
        #: Owned at construction rather than looked up through the registry:
        #: `registry.py` imports THIS module to build `AltiumEngine`, so a
        #: registry lookup here (`get("altium").dialect`) would be a circular
        #: import, not just an indirection. This module already names its own
        #: simulator in the source (`tests/test_no_simulator_name_branching.py`
        #: allowlists it for exactly that reason), so importing its own
        #: dialect directly costs nothing a registry lookup would have bought.
        self._dialect: Dialect = dialect or AltiumDialect()
        self._driver: Optional[AltiumDriver] = None
        #: Altium pids that existed before THIS engine started a session, so
        #: close() can kill only what this campaign launched -- never a
        #: session the user already had open. Mirrors driver.py's own
        #: before/after snapshot around run_script rather than reimplementing
        #: it with different rules.
        self._before_pids: frozenset[int] = frozenset()

    @property
    def available(self) -> bool:
        return bool(self.exe)

    def discover(self) -> Optional[str]:
        return find_altium()

    def version(self, exe: str) -> Optional[str]:
        return file_version(exe)

    def run_campaign(self, decks, *, tsettle: float,
                     signals: list[MeasurementSignal], workdir: Path,
                     progress: Optional[Callable[[int, int], None]] = None,
                     op_point=None, op_point_save_all: bool = False,
                     ) -> dict[int, SimResult]:
        """`op_point_save_all` (D3) is accepted for parity with LTspice's
        `run_deck` but ignored here -- Altium's `.PLOT` mechanism has no
        save-all mode to toggle; every requested expression is probed
        explicitly regardless.
        """
        # Imported here, not at module level: op_point.py imports
        # measure_signal from ltspice.py, so a top-level import would risk
        # the same cycle Task 4 avoided there.
        from app.services.simulators.op_point import probe_vectors

        if not self.exe:
            raise SimulatorUnavailable(
                "Altium Designer (X2.EXE) was not found. Install it, or run "
                "this campaign on a machine that has it, or pass an explicit "
                "path as AltiumEngine(exe=...)."
            )

        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)

        # Every deck is staged BEFORE the session starts: the one Altium
        # session opens all of them up front (see batch.py's module docstring)
        # and there is no later opportunity to add one.
        #
        # request_outputs is called here, not trusted to the netlist's own
        # author: the signals a campaign measures come from the UI, and a
        # deck's own .PROBE/.PLOT lines happening to already cover them is a
        # coincidence, not a contract. request_outputs is additive and
        # idempotent -- a signal already probed is never probed twice, and
        # every directive the author wrote survives untouched -- so calling
        # it unconditionally is always safe.
        netlists: dict[int, Path] = {}
        for deck in decks:
            deck_dir = workdir / f"deck_{deck.fault_id:04d}"
            deck_dir.mkdir(parents=True, exist_ok=True)
            path = deck_dir / f"deck_{deck.fault_id:04d}.nsx"
            netlist = self._dialect.request_outputs(deck.netlist, signals)
            # Feature 10, D7: the operating-point probes go on the golden
            # deck (fault_id 0) only -- a fault deck's circuit is perturbed,
            # so its operating point is not the golden one this feature
            # backfills. The plan's own probes and reducer expect exactly
            # this deck-0-only split (task brief, Step 3).
            if op_point and deck.fault_id == 0:
                netlist = self._dialect.request_expressions(
                    netlist, probe_vectors(op_point))
            path.write_text(netlist, encoding="utf-8")
            netlists[deck.fault_id] = path

        self._before_pids = _x2_pids()
        if self._driver is None:
            self._driver = AltiumDriver(
                exe=self.exe, work_root=self._work_root or workdir)

        total = len(netlists)

        def _on_deck(index: int, _total: int, _deck: DeckResult) -> None:
            if progress:
                progress(index, total)

        batch = simulate_batch(self._driver, netlists, progress=_on_deck)

        return {deck.fault_id: self._measure(
                    batch.get(deck.fault_id), signals, tsettle,
                    op_point=op_point if deck.fault_id == 0 else None)
                for deck in decks}

    def _current_key(self, data, s: MeasurementSignal,
                     netlist: str = "") -> str:
        """Which `.sdf` wave name answers a current signal.

        `request_outputs` (altium_dialect.py) always probes a current under
        the SCHEMATIC designator -- that is the only name Altium's `.PROBE`
        accepts -- so that is the name the `.sdf` actually carries (Altium
        lower-cases it: `i(r1)`; a diode's is `id(d1)`, see
        `current_names`). A signal built from the BOM already names
        the device that way, but one built by reading the netlist directly
        may instead carry the CARD name (`RR1`).

        `to_schematic` is NOT a no-op on a name that is already a schematic
        designator: it strips a device letter followed by a letter, so
        called directly on `LED1` (not a card) it wrongly returns `ED1`,
        and on `IC1` it wrongly returns `C1` -- silently colliding with a
        different device's wave if one happens to be probed in the same
        deck. `request_outputs` avoids this by resolving through `to_card`
        first (altium_dialect.py); this does the same: `device` is resolved
        to its real netlist card via `to_card` (a no-op if it is not
        actually a card), and only THAT is passed to `to_schematic`. If
        `netlist` is not available, `device` is used as-is -- the same
        idempotent resolution `request_outputs` performs, minus the lookup
        this caller cannot do without the netlist text.

        If the resulting wave does not exist, `s.key()` (the name as the
        caller wrote it) is returned unchanged so `data.require` raises with
        an explicit, honest error rather than this method guessing a wave
        that was never written.
        """
        device = s.device or s.a
        card = self._dialect.to_card(device, netlist) if netlist else device
        _, wave = current_names(card, self._dialect.to_schematic(card))
        if data.get(wave) is not None:
            return wave
        return s.key()

    def _measure(self, deck_result: Optional[DeckResult],
                signals: list[MeasurementSignal], tsettle: float,
                op_point=None) -> SimResult:
        """One deck's `.sdf` -> `SimResult`, or an explicit failure.

        Never returns "ok" with an empty `measures`: a deck that produced no
        `.sdf`, or whose `.sdf` is missing a requested wave, is `"failed"`
        with a reason -- an empty-but-"ok" result would read downstream as
        "fault not detected", which is the inflated-coverage failure this
        module exists to prevent.

        Never raises either. Every deck is measured only after the whole
        session has run, so an exception here would discard the results of
        every deck Altium already simulated -- one unreadable file must cost
        its own deck, not the campaign.

        `op_point` (feature 10, D2/D7) is non-None only for the golden deck
        (fault_id 0, see `run_campaign`) -- a fault deck's operating point is
        not the golden one this feature backfills.
        """
        if deck_result is None or not deck_result.ok:
            error = (deck_result.error if deck_result and deck_result.error
                     else "Altium produced no .sdf for this deck")
            seconds = deck_result.seconds if deck_result else 0.0
            return SimResult("failed", error=error, seconds=seconds)

        try:
            return self._measure_sdf(deck_result, signals, tsettle, op_point)
        except Exception as exc:                                  # noqa: BLE001
            return SimResult(
                "failed", seconds=deck_result.seconds,
                error=(f"could not read Altium's results for this deck: "
                       f"{type(exc).__name__}: {exc}"))

    def _measure_sdf(self, deck_result: DeckResult,
                     signals: list[MeasurementSignal],
                     tsettle: float, op_point=None) -> SimResult:
        try:
            data = read_sdf(deck_result.sdf_path)
        except SdfError as exc:
            return SimResult("failed", error=str(exc),
                             seconds=deck_result.seconds)

        # The staged deck's own netlist, read back so a current signal can
        # be resolved through its real card (see _current_key). Best-effort:
        # a deck result carrying no netlist path, or one that vanished, just
        # falls back to _current_key's device-as-is behavior.
        netlist_text = ""
        if deck_result.netlist is not None:
            try:
                netlist_text = deck_result.netlist.read_text(encoding="utf-8")
            except OSError:
                netlist_text = ""

        measures: dict[str, float] = {}
        waves: dict[str, tuple[list[float], list[float]]] = {}
        empty: list[str] = []
        for s in signals:
            try:
                key = (self._current_key(data, s, netlist_text)
                       if s.kind == "i" else s.key())
                wave = data.require(key)
            except SdfError as exc:
                return SimResult("failed", error=str(exc),
                                 seconds=deck_result.seconds)

            # Present but empty is not the same as missing: Altium declares
            # every probed wave even when the analysis stopped before its
            # first timepoint, and saves the file with `WavePoints: 0`.
            if len(wave) == 0:
                empty.append(s.key())
                continue

            x = np.asarray(wave.x, dtype=np.float64)
            y = np.asarray(wave.y, dtype=np.float64)
            for p, v in measure_signal(x, y, PARAMS, tsettle).items():
                if np.isfinite(v):
                    measures[f"{s.key()}.{p}"] = float(v)
            waves[s.key()] = decimate(x, y)

        if empty:
            return SimResult(
                "failed", seconds=deck_result.seconds,
                error=("Altium could not generate data for this fault: the "
                       "results file it saved has no data points for "
                       f"{', '.join(empty)}. The analysis most likely stopped "
                       "before its first timestep (a fault can leave the "
                       "circuit with no solvable operating point), so there "
                       "is nothing to measure."))

        raw_bytes = (deck_result.sdf_path.stat().st_size
                    if deck_result.sdf_path and deck_result.sdf_path.exists()
                    else 0)

        op = None
        warnings: list[str] = []
        if op_point:
            # Imported here, not at module level: op_point.py imports
            # measure_signal from ltspice.py, so a top-level import would
            # risk the same cycle Task 4 avoided there.
            from app.services.simulators.op_point import reduce_op_point

            # Every wave the .sdf carries becomes a lookup `reduce_op_point`
            # can use -- unlike `measures` above, which only covers the
            # caller's detection `signals`, the reducer needs arbitrary node
            # voltages and device currents/power that were never in that
            # list. All waves share one time axis in practice; a wave whose
            # `x` differs in length (a rare Altium quirk) is resampled onto
            # the first wave's axis rather than dropped, so it still
            # contributes to the reduction instead of silently vanishing.
            #
            # A side measurement on deck 0: a bug here costs only the
            # operating point (an empty result and a warning), never the
            # golden deck the whole campaign depends on.
            try:
                names = data.signal_names
                first = data.require(names[0])
                x_op = np.asarray(first.x, dtype=np.float64)
                op_data: dict[str, np.ndarray] = {}
                for name in names:
                    wave = data.require(name)
                    y = np.asarray(wave.y, dtype=np.float64)
                    if len(wave.x) != len(x_op):
                        wave_x = np.asarray(wave.x, dtype=np.float64)
                        y = np.interp(x_op, wave_x, y)
                    op_data[name] = y
                op = reduce_op_point(x_op, op_data, op_point, tsettle)
            except Exception as exc:                          # noqa: BLE001
                op = {}
                warnings.append(f"operating point not measured: {type(exc).__name__}: {exc}")

        return SimResult("ok", measures=measures, warnings=warnings,
                         seconds=deck_result.seconds, raw_bytes=raw_bytes,
                         waves=waves, op_point=op)

    def close(self) -> None:
        """End the Altium session this engine started; release its handles.

        Altium holds the `.nsx` (and, once written, the `.sdf`) of every open
        document for as long as it lives, so the campaign's scratch directory
        cannot be deleted until the process that opened them is gone.

        `simulate_batch` already kills every Altium instance IT launched at
        the end of each session it drives (see batch.py's `_run_session` ->
        driver.py's `_kill_new`), so on the normal path nothing is usually
        still running by the time `run_campaign` returns. This is the
        backstop for the abnormal path -- a campaign interrupted before that
        teardown ran. Only pids that were NOT present before this engine
        started its session are killed, so a session the user already had
        open before the campaign began is never touched.
        """
        if self._driver is None:
            return
        _kill_new(self._before_pids)
        self._driver = None
