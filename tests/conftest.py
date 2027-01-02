import pytest


@pytest.fixture(autouse=True)
def _animations_on(monkeypatch):
    """Cloud machines turn Windows animations off. The tests check RVL with them on."""
    from rvl.ui import tokens

    monkeypatch.setattr(tokens, "_os_reduced_motion_cache", (float("inf"), False))
