"""
SLIKWORKS simulation runner: LTspice on a machine that has it.

WHY THIS PROGRAM EXISTS
    The reliability-standards service runs in a Linux container. LTspice is a
    native Windows/macOS binary, so the service cannot execute it -- and it
    cannot ask a laptop to, either, because a laptop has no public address and
    no inbound ports. So the laptop connects OUT and asks for work. That is all
    this is: pair once, then long-poll for campaigns and run them locally.

WHAT IT IS TRUSTED WITH
    It executes decks the server built and reports measurements. It does not
    decide whether a fault was detected and it does not compute coverage --
    those come from the server, from these numbers. A machine with a different
    LTspice build therefore reports different physics, which is recorded against
    the run, but never a different verdict.

WHY IT SHARES THE SERVER'S CODE
    It imports app.services.executors and runs decks through the very same
    LocalExecutor the server uses when LTspice happens to be installed
    alongside it. Measurement, decimation and the runaway guards are one
    implementation, not two that have to be kept in agreement.
"""

# 1.0.1: the job payload no longer carries tstep/tstop -- the deck's own .tran
# is authoritative. A 1.0.0 runner does float(job["tstep"]) and dies with
# KeyError on the new payload, so every paired machine must move off 1.0.0.
# 1.0.2: re-pairing while the runner was already polling did not take effect
# (Supervisor.start() saw the live thread and returned), so the loop kept using
# the deleted token and the machine stayed offline. restart() now swaps it.
# 1.0.3: LTspice `.raw` is now written BINARY (was `-b -ascii`) and the size cap
# is 4000 MB (was 40 MB). A 1.0.2 runner wrote ASCII and killed any large-but-
# healthy circuit as a "runaway" at 40 MB, failing the golden run; every paired
# machine must move off 1.0.2 for large circuits to simulate.
# 1.1.2: an Altium deck whose .sdf has no data points (the analysis stopped
# before its first timestep) raised out of run_campaign and failed the whole
# campaign. It now fails only that deck; a 1.1.1 runner loses every result.
# 1.2.0: measures each part's operating point on the golden deck (feature 10);
# an older runner ignores opPoint and the run reads runner_outdated.
# 1.3.0: runs ngspice campaigns (Altium decks through the altium2ngspice
# converter) and reports the simulator name and version it ran.
# 1.4.0: ngspice measures the golden deck's operating point (F18), including
# IC power through 0 V pin sense sources; a 1.3.0 runner reads runner_outdated.
RUNNER_VERSION = "1.4.0"
