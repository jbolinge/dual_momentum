"""Shared pytest fixtures."""

import pytest

from dm import data


@pytest.fixture(autouse=True)
def _reset_thetadata_fallback_latch():
    """Ensure each test starts with a fresh ThetaData-fallback-warning latch."""
    data._reset_fallback_warning()
    yield
    data._reset_fallback_warning()
