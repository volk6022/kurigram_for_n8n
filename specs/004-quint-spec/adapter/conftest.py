"""Make the real fleet_manager `app` package importable from the adapter tests.

The conformance harness drives the REAL app.services.budget code, so fleet_manager
must be on sys.path even when pytest is invoked from elsewhere.
"""
import pathlib
import sys

# adapter/ -> 004-quint-spec/ -> specs/ -> kurigram_for_n8n/ -> + fleet_manager
FLEET = pathlib.Path(__file__).resolve().parents[3] / "fleet_manager"
if str(FLEET) not in sys.path:
    sys.path.insert(0, str(FLEET))
