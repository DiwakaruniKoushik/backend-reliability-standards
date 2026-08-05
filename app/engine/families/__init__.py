"""
IEC 61709 family plugins.

One module per component family, each implementing the family protocol in
engine/ports.py. A plugin owns its own stress model, its constant tables, and the
inputs it requires; it knows nothing about the three norm axes, persistence or HTTP.
It is selected by the `family` marker on a taxonomy row and reached only through
engine/registry.py.

Anything SHARED across families stays one level up in engine/ -- the Eq (3)/(6)
maths, the taxonomy, the domain dataclasses. taxonomy.py in particular is not the
operating norm's private property: the base norm reads it to validate its 61709
mappings, the netlist parser derives VALID_FAMILIES from it, and the taxonomy
endpoint serves it.
"""