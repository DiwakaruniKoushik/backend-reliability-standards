# app/services/mode_overrides.py
"""The failure-mode overlay: a standard split plus the user's changes to it
(feature batch 13-17, F13 D5/D6, contracts C1 and C2).

WHY AN OVERLAY AND NOT A STORED LIST
    The standard split is recomputed whenever lambda_op, the type, the
    environment or a mode-only input changes. If the user's edited list were
    stored instead, every such recompute would have to choose between the new
    split and the user's list, and either choice loses information. Keeping the
    user's changes as a list of overrides on the component envelope (next to
    partData and operatingPoint, so neither a full-replace `request` nor a draft
    edit can drop it) and applying them to whatever split is current keeps both:
    the standard stays live where the user has not taken over.

THREE KINDS (C2)
    edit   : changes a standard mode, named by its standard key.
    remove : soft-deletes a standard mode. Restoring it = deleting the override.
    custom : adds a mode with its own key ("cm_" + 8 hex, server-generated).

    An edit or remove whose key the current split lacks (the type changed, or
    the split is not known yet) is reported as ORPHANED: kept, never applied
    silently (F13 edge cases).

LEGACY `addedModes` (feature 9)
    Read-time compatibility: each entry becomes a `custom` override keeping its
    old key (its name, or the Annex A key it was added from), so its FMEDA rows
    and simulation runs still link up (D13). An entry added from a STANDARD key
    (the old endpoint stored `custom: false`) is converted with `simulateAs` set
    to that key, because the planner used to inject it as that key: converting
    it to "not simulated" would silently change an existing campaign. New writes
    go to `modeOverrides` only; the first modes PUT (or the migration script)
    moves the legacy entries across for good.

PURE
    Nothing here touches the database. The mechanism catalogue is imported at
    call time so the simulation task can add keys without an import cycle.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping, Optional

from app.models.mode_contract import new_custom_key

_SIM_KEYS = ("simulateAs", "simulate_as")


def _has_simulate_as(o: Mapping[str, Any]) -> bool:
    return any(k in o for k in _SIM_KEYS)


def _simulate_as(o: Mapping[str, Any]) -> Optional[str]:
    for k in _SIM_KEYS:
        if k in o:
            return o[k]
    return None


# -- legacy addedModes ---------------------------------------------------------

def legacy_added_to_overrides(added: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Convert feature-9 `addedModes` entries to `custom` overrides (C2)."""
    out: list[dict[str, Any]] = []
    for a in added or []:
        key = str(a.get("mode") or "").strip()
        if not key:
            continue
        o: dict[str, Any] = {
            "kind": "custom", "mode": key,
            "label": str(a.get("label") or key),
            "percent": float(a.get("percent") or 0.0),
        }
        if a.get("description"):
            o["description"] = a["description"]
        if not a.get("custom"):
            # Added from a standard key: the planner injected it as that key.
            o["simulateAs"] = key
        out.append(o)
    return out


def effective_overrides(comp: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The overrides in force for a stored component: `modeOverrides`, plus any
    legacy `addedModes` entry whose key no override already names."""
    stored = [dict(o) for o in (comp.get("modeOverrides") or [])]
    named = {str(o.get("mode")) for o in stored if o.get("mode")}
    legacy = [o for o in legacy_added_to_overrides(comp.get("addedModes") or [])
              if o["mode"] not in named]
    return stored + legacy


# -- the overlay ---------------------------------------------------------------

def _num(v: Any) -> Optional[float]:
    return None if v is None else float(v)


def apply_overrides(standard_modes: list[dict[str, Any]], overrides: list[dict[str, Any]],
                    lambda_op: float) -> tuple[list[dict[str, Any]], list[dict[str, Any]],
                                               list[dict[str, Any]]]:
    """Apply `overrides` to a standard split.

    Returns (effective modes in the C1 shape, removed standard modes, orphaned
    overrides). Effective modes keep the standard order (removed ones left out),
    then the custom modes in override order. Every `lambda_mode` is
    lambda_op * percent / 100.

    `simulate_as` is written only where an override sets it (present-and-null
    included); otherwise the key stays absent and `mode_simulate_as` applies the
    default. That is the absent-vs-null contract of C1.
    """
    lam = float(lambda_op or 0.0)
    edits: dict[str, dict[str, Any]] = {}
    removes: dict[str, dict[str, Any]] = {}
    customs: list[dict[str, Any]] = []
    for o in overrides or []:
        kind = o.get("kind")
        key = str(o.get("mode") or "")
        if kind == "edit" and key:
            edits[key] = o
        elif kind == "remove" and key:
            removes[key] = o
        elif kind == "custom" and key:
            customs.append(o)

    std_keys = {str(m.get("mode")) for m in standard_modes}
    modes: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    for m in standard_modes:
        key = str(m.get("mode"))
        std_pct = float(m.get("percent") or 0.0)
        if key in removes:
            removed.append({"mode": key, "label": str(m.get("label") or key),
                            "standard_percent": std_pct, "note": removes[key].get("note")})
            continue
        row: dict[str, Any] = {
            "mode": key, "label": str(m.get("label") or key), "percent": std_pct,
            "lambda_mode": lam * std_pct / 100.0, "source": "standard",
            "standard_percent": std_pct, "params": {}, "note": None,
            "description": m.get("description"),
        }
        e = edits.get(key)
        if e is not None:
            pct = _num(e.get("percent"))
            if pct is not None:
                row["percent"] = pct
                row["lambda_mode"] = lam * pct / 100.0
            if e.get("label"):
                row["label"] = str(e["label"])
            if e.get("description"):
                row["description"] = e["description"]
            row["params"] = dict(e.get("params") or {})
            row["note"] = e.get("note")
            row["source"] = "edited"
            if _has_simulate_as(e):
                row["simulate_as"] = _simulate_as(e)
        modes.append(row)

    orphaned: list[dict[str, Any]] = []
    for kind, group in (("edit", edits), ("remove", removes)):
        for key in group:
            if key not in std_keys:
                orphaned.append({"mode": key, "kind": kind,
                                 "reason": f"the current standard split has no mode {key!r}"})

    for c in customs:
        key = str(c["mode"])
        if key in std_keys:
            orphaned.append({"mode": key, "kind": "custom",
                             "reason": f"the standard split already has a mode {key!r}"})
            continue
        pct = float(c.get("percent") or 0.0)
        row = {
            "mode": key, "label": str(c.get("label") or key), "percent": pct,
            "lambda_mode": lam * pct / 100.0, "source": "custom", "standard_percent": None,
            "params": dict(c.get("params") or {}), "note": c.get("note"),
            "description": c.get("description"),
        }
        if _has_simulate_as(c):
            row["simulate_as"] = _simulate_as(c)
        modes.append(row)
    return modes, removed, orphaned


def overlay_breakdown(breakdown: dict[str, Any], overrides: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply the overlay to a breakdown whose `modes` is the STANDARD split.

    Returns a new breakdown dict: effective `modes`, and the removed standard
    modes in `modes_detail["removed"]` (C1). Used by every stored compute site,
    so they cannot drift apart.
    """
    out = dict(breakdown)
    modes, removed, _orphaned = apply_overrides(
        list(out.get("modes") or []), overrides, float(out.get("lambda_op") or 0.0))
    out["modes"] = modes
    detail = dict(out.get("modes_detail") or {})
    detail["removed"] = removed
    out["modes_detail"] = detail
    return out


# -- validation ----------------------------------------------------------------

def _mechanisms() -> dict[str, Any]:
    from app.engine.injection import recipes   # at call time: A3 adds keys
    return recipes.MECHANISMS


def _check_params(where: str, params: Any, mech: Any) -> None:
    if params is None:
        return
    if not isinstance(params, Mapping):
        raise ValueError(f"{where}: params must be an object of name -> number")
    known = set((getattr(mech, "params", None) or {}).keys()) if mech is not None else None
    for name, v in params.items():
        values = v if isinstance(v, list) else [v]
        if isinstance(v, list) and not v:
            raise ValueError(f"{where}: params.{name} is an empty sweep list")
        for x in values:
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
                raise ValueError(f"{where}: params.{name} must be a number or a list of numbers")
            if name == "pct" and x <= -100:
                raise ValueError(f"{where}: params.pct must be > -100 (got {x})")
            if name in ("ohms", "severity") and x <= 0:
                raise ValueError(f"{where}: params.{name} must be > 0 (got {x})")
        if known is not None and name not in known:
            raise ValueError(
                f"{where}: mechanism {getattr(mech, 'mode', '?')!r} has no param {name!r}"
                + (f" (it takes {sorted(known)})" if known else " (it takes none)"))


def normalise_overrides(raw: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Validate a replacement overrides list and return it in stored form.

    Stored form: camelCase keys, None-valued keys dropped, except `simulateAs`,
    which is kept when given (null = not simulated, absent = default). A custom
    override without a key gets a fresh "cm_" key.

    Raises ValueError (which the routes map to 422) when: a percent is negative;
    a custom mode has no label; two overrides name the same mode; `simulateAs`
    is neither null, an injectable mechanism, nor the mode's own key; params are
    not numbers / non-empty number lists, are out of range, or are unknown to the
    chosen mechanism.
    """
    from app.models.reliability_component import ModeOverride

    mechs = _mechanisms()
    out: list[dict[str, Any]] = []
    seen: dict[str, str] = {}
    for i, item in enumerate(raw or []):
        o = item if isinstance(item, ModeOverride) else ModeOverride.model_validate(dict(item))
        d = o.model_dump(by_alias=True, exclude_none=True)
        d.pop("simulateAs", None)
        if "simulate_as" in o.model_fields_set:
            d["simulateAs"] = o.simulate_as
        if o.kind == "custom" and not d.get("mode"):
            d["mode"] = new_custom_key()
        key = str(d["mode"])
        where = f"override {i + 1} ({o.kind} {key!r})"
        if key in seen:
            raise ValueError(f"{where}: mode {key!r} is named by two overrides")
        seen[key] = o.kind
        if o.percent is not None and (not math.isfinite(o.percent) or o.percent < 0):
            raise ValueError(f"{where}: percent must be >= 0 (got {o.percent})")
        if o.kind == "custom":
            if not (o.label or "").strip():
                raise ValueError(f"{where}: a custom mode needs a label")
            d["percent"] = float(o.percent or 0.0)
        if o.kind == "remove":
            # A remove carries only its key and note; anything else is noise.
            d = {k: v for k, v in d.items() if k in ("kind", "mode", "note")}
        if "label" in d:
            d["label"] = str(d["label"]).strip()
        sim = d.get("simulateAs") if "simulateAs" in d else None
        if sim is not None:
            mech = mechs.get(sim)
            injectable = mech is not None and getattr(mech, "rule", None) is not None
            if not injectable and sim != key:
                raise ValueError(
                    f"{where}: simulateAs {sim!r} is not an injectable mechanism")
        # The mechanism the params apply to: the chosen one, else (for a
        # standard key) the mode itself.
        mech_key = sim if "simulateAs" in d else (key if o.kind == "edit" else None)
        mech = mechs.get(mech_key) if mech_key else None
        if mech is not None and getattr(mech, "rule", None) is None:
            mech = None
        _check_params(where, d.get("params"), mech)
        out.append(d)
    return out


def check_labels_unique(modes: Iterable[Mapping[str, Any]]) -> None:
    """Labels must be unique per component, case-insensitively (D12)."""
    seen: dict[str, str] = {}
    for m in modes:
        label = str(m.get("label") or m.get("mode") or "").strip()
        k = label.casefold()
        if k in seen:
            raise ValueError(f"two failure modes are labelled {label!r}; labels must be unique")
        seen[k] = label
