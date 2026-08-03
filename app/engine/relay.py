# app/engine/relay.py
"""
Relay family plugin for IEC 61709:2017 -- clause 16, Tables 51-56. The most
complex family: THREE stress factors, two of them new.

    lambda = lambda_ref * pi_ES * pi_S * pi_T          (Eq 32)

  - pi_ES : electrical-stress factor -- a DISCRETE LOOKUP (Tables 52/53/54),
            NOT a formula. Indexed by relay class, stress region (1-4, computed
            from rated U/I via Figure 2), load type, and -- for general-purpose
            relays -- DC/AC and Au-coating, and -- for automotive -- tungsten
            pre-contact.
  - pi_S  : switching-rate factor -- pi_s(S, S_ref) (Eq 7/8).
  - pi_T  : temperature factor -- Eq 5/6 on theta_amb (NOT theta_op; Table 56 is
            indexed by ambient), 2 constant sets by supporting construction
            (Table 55): plastic (Ea2=None) and metal/glass/ceramic (Ea2=0.0).

RELAY CLASSES (taxonomy leaves): low_current, general_purpose, automotive.
The pi_ES table STRUCTURE differs by class, so the lookup branches on class.

FAIL LOUD: every "-" cell in the tables, and every region/class combination the
standard does not tabulate (low-current inductive in regions 1/4; automotive in
regions 1/2), raises MissingRequiredInput rather than fabricating a value.

INPUTS (all from the relay request block, resolved before this plugin):
  u_rat, i_rat            -> stress region (Figure 2)
  load_type               -> "resistive" | "capacitive" | "inductive"
  current_type            -> "dc" | "ac"   (general-purpose only)
  au_coating              -> bool           (general-purpose region 1 only)
  tungsten_pre_contact    -> bool           (automotive only)
  s, s_ref                -> pi_S
  supporting_construction -> "plastic" | "metal_glass_ceramic"  (pi_T)
  theta_amb (== theta_op) -> pi_T temperature
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.engine.constants import BOLTZMANN_EV
from app.engine.exceptions import MissingRequiredInput
from app.engine.stress_factors import pi_s, pi_t_steps, relay_stress_region
from app.engine.types import FamilyResult


# --- Table 55: pi_T constants by supporting construction --------------------
# Verified against Table 56 (theta_amb columns 40/70/100/125).
RELAY_PI_T = {
    # construction:          (A,     Ea1,   Ea2)
    "plastic":               (1.0,   0.175, None),   # Ea2 = "-" -> single-energy Eq 5
    "metal_glass_ceramic":   (0.006, 0.646, 0.0),    # Ea2 = literal 0.0 (two-energy, constant 2nd term)
}

# --- Table 52: pi_ES for LOW-CURRENT relays (region -> load -> value) -------
# None == "-" (undefined; fail loud).
_PI_ES_LOW_CURRENT = {
    #        resistive  capacitive  inductive
    1: {"resistive": 2, "capacitive": 2,  "inductive": None},
    2: {"resistive": 1, "capacitive": 8,  "inductive": 8},
    3: {"resistive": 2, "capacitive": 20, "inductive": 40},
    4: {"resistive": 8, "capacitive": 40, "inductive": None},
}

# --- Table 53: pi_ES for GENERAL-PURPOSE relays -----------------------------
# region -> load -> current_type -> value. Region 1 additionally splits on
# Au-coating, so region 1 is keyed as (1, au_coating_bool).
_PI_ES_GENERAL = {
    # region 1 WITHOUT Au-coating
    (1, False): {
        "resistive":  {"dc": 50, "ac": 50},
        "capacitive": {"dc": 2,  "ac": 1},
        "inductive":  {"dc": None, "ac": None},
    },
    # region 1 WITH Au-coating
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

# --- Table 54: pi_ES for AUTOMOTIVE relays (regions 3,4 only) ---------------
# region -> load -> (main, tungsten_pre_contact). Only regions 3 and 4 are
# tabulated; regions 1/2 fail loud.
_PI_ES_AUTOMOTIVE = {
    3: {
        "resistive":  (1, 1),      # no parenthetical -> tungsten value == main
        "capacitive": (2, 1),      # main 2, tungsten pre-contact 1
        "inductive":  (2, 1),
    },
    4: {
        "resistive":  (1, 1),
        "capacitive": (2, 1),
        "inductive":  (5, 1),
    },
}

_LOADS = ("resistive", "capacitive", "inductive")


@dataclass(frozen=True)
class RelayConditions:
    relay_class: str                 # low_current | general_purpose | automotive
    theta_amb: float                 # == theta_op; pi_T is on ambient
    theta_ref: float                 # 40 (Table 56 reference)
    # pi_ES inputs
    u_rat: Optional[float] = None
    i_rat: Optional[float] = None
    load_type: Optional[str] = None
    current_type: Optional[str] = None      # dc | ac (general-purpose)
    au_coating: Optional[bool] = None        # general-purpose region 1
    tungsten_pre_contact: Optional[bool] = None  # automotive
    # pi_S inputs
    s: Optional[float] = None
    s_ref: Optional[float] = None
    # pi_T input
    supporting_construction: Optional[str] = None


def build_conditions(row: dict, ctx: "OperatingInputs") -> RelayConditions:
    """Flatten a resolved relay row + the relay input block (ctx.relay). theta_op
    carries theta_amb for relays (pi_T is on ambient). The relay dict holds the
    electrical-stress / switching / construction inputs."""
    r = ctx.relay or {}
    return RelayConditions(
        relay_class=row["relay_class"],
        theta_amb=ctx.theta_op,
        theta_ref=ctx.theta_ref,
        u_rat=r.get("u_rat"),
        i_rat=r.get("i_rat"),
        load_type=r.get("load_type"),
        current_type=r.get("current_type"),
        au_coating=r.get("au_coating"),
        tungsten_pre_contact=r.get("tungsten_pre_contact"),
        s=r.get("s"),
        s_ref=r.get("s_ref"),
        supporting_construction=r.get("supporting_construction"),
    )


def _require(value, name, ctx):
    if value is None:
        raise MissingRequiredInput(name, f"relay pi_ES requires {name} ({ctx}).")
    return value


def _resolve_pi_es(c: RelayConditions) -> tuple[float, int, dict]:
    """Compute the stress region from rated U/I, then look up pi_ES by class.
    Returns (value, region, detail). Fail loud on any undefined cell."""
    u = _require(c.u_rat, "u_rat", "rated switching voltage for the stress region")
    i = _require(c.i_rat, "i_rat", "rated current for the stress region")
    load = _require(c.load_type, "load_type", "resistive / capacitive / inductive")
    if load not in _LOADS:
        raise MissingRequiredInput("load_type", f"load_type must be one of {_LOADS}, got {load!r}.")

    region = relay_stress_region(u, i)

    if c.relay_class == "low_current":
        val = _PI_ES_LOW_CURRENT[region][load]
        if val is None:
            raise MissingRequiredInput(
                "pi_ES",
                f"pi_ES is not defined for low-current relays with {load} load in "
                f"stress region {region} (Table 52 '-').",
            )
        detail = {"table": "52", "region": region, "load": load}
        return float(val), region, detail

    if c.relay_class == "general_purpose":
        ctype = _require(c.current_type, "current_type", "DC or AC for general-purpose relays")
        if ctype not in ("dc", "ac"):
            raise MissingRequiredInput("current_type", f"current_type must be 'dc' or 'ac', got {ctype!r}.")
        if region == 1:
            au = _require(c.au_coating, "au_coating", "Au-coating (yes/no) for general-purpose region 1")
            region_key = (1, bool(au))
        else:
            region_key = region
        val = _PI_ES_GENERAL[region_key][load][ctype]
        if val is None:
            raise MissingRequiredInput(
                "pi_ES",
                f"pi_ES is not defined for general-purpose relays with {load} "
                f"load in stress region {region} (Table 53 '-').",
            )
        detail = {"table": "53", "region": region, "load": load, "current_type": ctype,
                  "au_coating": (region == 1 and bool(c.au_coating))}
        return float(val), region, detail

    if c.relay_class == "automotive":
        if region not in _PI_ES_AUTOMOTIVE:
            raise MissingRequiredInput(
                "pi_ES",
                f"pi_ES is not defined for automotive relays in stress region "
                f"{region}; Table 54 only tabulates regions 3 and 4.",
            )
        main, tungsten = _PI_ES_AUTOMOTIVE[region][load]
        use_tungsten = bool(c.tungsten_pre_contact)
        val = tungsten if use_tungsten else main
        detail = {"table": "54", "region": region, "load": load,
                  "tungsten_pre_contact": use_tungsten}
        return float(val), region, detail

    raise MissingRequiredInput(
        "relay_class",
        f"unknown relay class {c.relay_class!r}; expected low_current / "
        f"general_purpose / automotive.",
    )


def evaluate(conditions: RelayConditions) -> FamilyResult:
    """lambda = lambda_ref * pi_ES * pi_S * pi_T."""
    flags: list[str] = []

    # pi_ES -- discrete lookup.
    pi_es_value, region, es_detail = _resolve_pi_es(conditions)

    # pi_S -- switching rate.
    s = _require(conditions.s, "s", "switching rate (cycles/hour)")
    s_ref = _require(conditions.s_ref, "s_ref", "reference switching rate (cycles/hour)")
    pi_s_value = pi_s(s, s_ref)  # raises on S < 0.01

    # pi_T -- on theta_amb, by supporting construction.
    construction = _require(
        conditions.supporting_construction, "supporting_construction",
        "plastic or metal_glass_ceramic",
    )
    try:
        A, ea1, ea2 = RELAY_PI_T[construction]
    except KeyError:
        raise MissingRequiredInput(
            "supporting_construction",
            f"unknown supporting_construction {construction!r}; expected "
            f"'plastic' or 'metal_glass_ceramic'.",
        )
    pi_t_detail = pi_t_steps(conditions.theta_amb, conditions.theta_ref, A, ea1, ea2)
    pi_t_value = pi_t_detail["pi_T"]

    factors = {"pi_ES": pi_es_value, "pi_S": pi_s_value, "pi_T": pi_t_value}

    # --- audit ---
    z = pi_t_detail["z"]; z_ref = pi_t_detail["z_ref"]
    if ea2 is None:
        pi_t_formula = (
            f"pi_T = exp[Ea1*(z - z_ref)]  (Eq 5, single energy; A={A}, "
            f"Ea1={ea1} eV, '{construction}', on theta_amb; T0=313 K)"
        )
    else:
        pi_t_formula = (
            f"pi_T = [A*exp(Ea1*z)+(1-A)*exp(Ea2*z)]/[...z_ref...]  (Eq 6; A={A}, "
            f"Ea1={ea1} eV, Ea2={ea2} eV, '{construction}', on theta_amb; T0=313 K)"
        )

    detail = {
        "relay_class": conditions.relay_class,
        "stress_region": region,
        "pi_ES_source": es_detail,
        "pi_S_expr": (
            f"pi_S = 1 (0.01 <= S={s} <= S_ref={s_ref})" if pi_s_value == 1.0
            else f"pi_S = S/S_ref = {s}/{s_ref} = {pi_s_value:.4g}"
        ),
        "supporting_construction": construction,
        "A": A, "ea1": ea1, "ea2": ea2,
        "pi_T_formula": pi_t_formula,
        "pi_U_formula": "n/a (relays use pi_ES, pi_S, pi_T; no pi_U)",
        "pi_T_steps": [
            {"label": "z", "expr": f"(1/{BOLTZMANN_EV:.3e})*(1/313 - 1/{pi_t_detail['t_op_K']:.2f})", "value": z},
            {"label": "z_ref", "expr": f"(1/{BOLTZMANN_EV:.3e})*(1/313 - 1/{pi_t_detail['t_ref_K']:.2f})", "value": z_ref},
            {"label": "pi_T", "expr": pi_t_formula, "value": pi_t_value},
        ],
        "pi_U_steps": [],
    }

    return FamilyResult(factors=factors, detail=detail, flags=flags)