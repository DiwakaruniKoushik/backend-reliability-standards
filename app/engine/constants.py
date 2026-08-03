# app/engine/constants.py
"""
Physical constants for IEC 61709:2017 stress-factor calculations.

These values are fixed by the standard. Do not "improve" them:
- KELVIN_OFFSET is 273 exactly (NOT 273.15). The standard defines
  T = theta + 273 and T0 = 313 K. Using 273.15 makes T_op != T0 at
  theta = 40 C, so z != 0 there, and every golden comparison against
  Tables 14/15 drifts a digit. Match the standard's convention.
- BOLTZMANN_EV (k0) and T0 are given directly in IEC 61709 Eq (6).
"""

# Boltzmann constant in eV/K, as specified in IEC 61709:2017 (k0).
BOLTZMANN_EV: float = 8.616e-5

# Reference ambient temperature pivot in Kelvin, as specified (T0).
# This fixed pivot is what makes Eq (6) independent of theta_ref.
T0_KELVIN: float = 313.0

# Celsius-to-Kelvin offset PER THE STANDARD. Intentionally 273, not 273.15.
KELVIN_OFFSET: float = 273.0