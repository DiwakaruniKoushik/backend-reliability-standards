# app/engine/switch.py
"""
Switches and push-buttons family plugin for IEC 61709:2017 -- clause 17,
Tables 57-59. Simpler than relays: ONE stress factor.

    lambda = lambda_ref * pi_ES          (Eq 35)

  - pi_ES : electrical-stress factor -- a DISCRETE LOOKUP (Tables 58/59), NOT a
            formula. Indexed by the switch category, the stress region (1-4,
            computed from rated U/I via Figure 3), the load type, and -- for the
            higher-electrical-stress category -- DC/AC and Au-coating.

There is NO pi_S and NO pi_T for switches: temperature and switching rate do not
enter Eq 35. lambda depends only on lambda_ref and the electrical-stress factor.

CATEGORIES (taxonomy leaves), from Table 57 / clause 17.2.2:
  - dip_fix_coding_foil : dip fix, coding switches, foil push-buttons.
                          pi_ES = 1 (clause 17.2.2 a). No inputs required.
  - light_current       : switches/push-buttons for light-current applications.
                          pi_ES from Table 58.
  - higher_load         : switches/push-buttons for higher load.
                          pi_ES from Table 59 (with DC/AC and Au-coating).

NOTE ON THE TABLES: Table 58 is numerically identical to relay Table 52, and
Table 59 to relay Table 53 (same values, same Figure region partition -- Figure
3 == Figure 2). Per an explicit decision these values are DUPLICATED here rather
than shared, so switches stay self-contained; a future refactor may extract a
shared pi_ES module. The stress-region computation IS shared
(relay_stress_region), since it is pure geometry from the identical figure.

FAIL LOUD: every "-" cell (light_current inductive R1/R4; higher_load inductive
R1) raises MissingRequiredInput rather than fabricating a value.

INPUTS (from the switch request block, via ctx.switch; dip_fix needs none):
  u_rat, i_rat  -> stress region (Figure 3)
  load_type     -> "resistive" | "capacitive" | "inductive"
  current_type  -> "dc" | "ac"   (higher_load only)
  au_coating    -> bool           (higher_load region 1 only)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.exceptions import MissingRequiredInput
from app.engine.stress_factors import relay_stress_region
from app.engine.types import FamilyResult

# --- Table 58: pi_ES for switches, LOW electrical stress --------------------
# (region -> load -> value). None == "-" (undefined; fail loud).
# Numerically identical to relay Table 52 (duplicated by decision).
_PI_ES_LOW = {
    1: {"resistive": 2, "capacitive": 2,  "inductive": None},
    2: {"resistive": 1, "capacitive": 8,  "inductive": 8},
    3: {"resistive": 2, "capacitive": 20, "inductive": 40},
    4: {"resistive": 8, "capacitive": 40, "inductive": None},
}

# --- Table 59: pi_ES for switches, HIGHER electrical stress -----------------
# region -> load -> current_type -> value. Region 1 splits on Au-coating, so it
# is keyed (1, au_coating_bool). Numerically identical to relay Table 53.
_PI_ES_HIGH = {
    (1, False): {
        "resistive":  {"dc": 50, "ac": 50},
        "capacitive": {"dc": 2,  "ac": 1},
        "inductive":  {"dc": None, "ac": None},
    },
    (1, True): {
        "resistive":  {"dc": 20, "ac": 10},
        "capacitive": {"dc": 2,  "ac": 1},
        "inductive":  {"dc": None, "ac": None},
    },
    2: {
        "resistive":  {"dc": 20, "ac": 10},
        "capacitive": {"dc": 10, "ac": 5},
        "inductive":  {"dc": 10, "ac": 5},
    },
    3: {
        "resistive":  {"dc": 2,  "ac": 1},
        "capacitive": {"dc": 10, "ac": 5},
        "inductive":  {"dc": 20, "ac": 10},
    },
    4: {
        "resistive":  {"dc": 10, "ac": 2},
        "capacitive": {"dc": 10, "ac": 5},
        "inductive":  {"dc": 50, "ac": 20},
    },
}

_LOADS = ("resistive", "capacitive", "inductive")


@dataclass(frozen=True)
class SwitchConditions:
    switch_category: str            # dip_fix_coding_foil | light_current | higher_load
    theta_op: float                 # recorded for the audit only (no pi_T)
    theta_ref: float
    u_rat: Optional[float] = None
    i_rat: Optional[float] = None
    load_type: Optional[str] = None
    current_type: Optional[str] = None      # dc | ac (higher_load)
    au_coating: Optional[bool] = None        # higher_load region 1


def build_conditions(row: dict, ctx: "OperatingInputs") -> SwitchConditions:
    """Flatten a resolved switch row + the switch input block (ctx.switch).
    theta_op/theta_ref are recorded but unused (Eq 35 has no pi_T). dip_fix
    needs no switch block."""
    s = ctx.switch or {}
    return SwitchConditions(
        switch_category=row["switch_category"],
        theta_op=ctx.theta_op,
        theta_ref=ctx.theta_ref,
        u_rat=s.get("u_rat"),
        i_rat=s.get("i_rat"),
        load_type=s.get("load_type"),
        current_type=s.get("current_type"),
        au_coating=s.get("au_coating"),
    )


def _require(value, name, ctx_msg):
    if value is None:
        raise MissingRequiredInput(name, f"switch pi_ES requires {name} ({ctx_msg}).")
    return value


def _resolve_pi_es(c: SwitchConditions) -> tuple[float, Optional[int], dict]:
    """dip_fix -> 1; else Table 58/59 lookup by region/load[/DC-AC/Au]. Fail
    loud on undefined cells."""
    if c.switch_category == "dip_fix_coding_foil":
        # Clause 17.2.2 a): pi_ES = 1, no inputs.
        return 1.0, None, {"table": "57a", "note": "dip fix / coding / foil: pi_ES = 1"}

    u = _require(c.u_rat, "u_rat", "rated switching voltage for the stress region")
    i = _require(c.i_rat, "i_rat", "rated current for the stress region")
    load = _require(c.load_type, "load_type", "resistive / capacitive / inductive")
    if load not in _LOADS:
        raise MissingRequiredInput("load_type", f"load_type must be one of {_LOADS}, got {load!r}.")

    region = relay_stress_region(u, i)  # Figure 3 == Figure 2 (shared geometry)

    if c.switch_category == "light_current":
        val = _PI_ES_LOW[region][load]
        if val is None:
            raise MissingRequiredInput(
                "pi_ES",
                f"pi_ES is not defined for light-current switches with {load} "
                f"load in stress region {region} (Table 58 '-').",
            )
        return float(val), region, {"table": "58", "region": region, "load": load}

    if c.switch_category == "higher_load":
        ctype = _require(c.current_type, "current_type", "DC or AC for higher-load switches")
        if ctype not in ("dc", "ac"):
            raise MissingRequiredInput("current_type", f"current_type must be 'dc' or 'ac', got {ctype!r}.")
        if region == 1:
            au = _require(c.au_coating, "au_coating", "Au-coating (yes/no) for higher-load region 1")
            region_key = (1, bool(au))
        else:
            region_key = region
        val = _PI_ES_HIGH[region_key][load][ctype]
        if val is None:
            raise MissingRequiredInput(
                "pi_ES",
                f"pi_ES is not defined for higher-load switches with {load} "
                f"load in stress region {region} (Table 59 '-').",
            )
        detail = {"table": "59", "region": region, "load": load, "current_type": ctype,
                  "au_coating": (region == 1 and bool(c.au_coating))}
        return float(val), region, detail

    raise MissingRequiredInput(
        "switch_category",
        f"unknown switch category {c.switch_category!r}; expected "
        f"dip_fix_coding_foil / light_current / higher_load.",
    )


def evaluate(conditions: SwitchConditions) -> FamilyResult:
    """lambda = lambda_ref * pi_ES."""
    pi_es_value, region, es_detail = _resolve_pi_es(conditions)

    factors = {"pi_ES": pi_es_value}

    flags: list[str] = []
    if conditions.switch_category == "dip_fix_coding_foil":
        flags.append(
            "pi_ES = 1 for dip fix / coding switches / foil push-buttons "
            "(IEC 61709 clause 17.2.2 a); lambda_op = lambda_ref."
        )

    detail = {
        "switch_category": conditions.switch_category,
        "stress_region": region,
        "pi_ES_source": es_detail,
        "pi_T_formula": "n/a (switches use pi_ES only; Eq 35 has no pi_T)",
        "pi_U_formula": "n/a (switches use pi_ES, not pi_U)",
        "pi_T_steps": [],
        "pi_U_steps": [],
    }

    return FamilyResult(factors=factors, detail=detail, flags=flags)