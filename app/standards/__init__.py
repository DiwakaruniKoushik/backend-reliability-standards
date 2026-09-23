"""Standards layer: which reliability standards exist, which axes each one
provides, and the adapters that let the failure-rate service dispatch to them.

This package's __init__ must stay free of engine imports: app/models imports
app.standards.catalogue, and the models layer is kept decoupled from physics."""
