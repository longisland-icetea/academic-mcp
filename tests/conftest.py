"""Test-wide guarantees, applied to every test in this directory.

The suite is documented as offline — "no network, no browser, no MinerU quota" —
and that promise needs enforcing now that a paper download also reaches out for
the supplementary material. `get_paper` in these tests is driven with a fake DOI
lookup and a temporary `texts/`, but the supplement step resolves against the
REAL library root and the real publisher pages: without the switch below, two
smoke tests quietly downloaded from nature.com and wrote `supp/10.1234_abc/`
into the operator's library (measured: the suite went from ~2 s to ~26 s).

Disabling it here also keeps the library clean, which matters more than the
seconds: a test must never decide that a real DOI has no supplementary material
and cache that verdict in `data/supp/`.
"""

from __future__ import annotations

import pytest

from academic_mcp.config import settings


@pytest.fixture(autouse=True)
def _offline_supplements(monkeypatch):
    """No test may talk to a publisher for a paper's appendix."""
    monkeypatch.setattr(settings, "supp_enabled", False)
