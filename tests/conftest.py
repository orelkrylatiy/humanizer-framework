import pytest


@pytest.fixture(autouse=True)
def disable_global_typo_noise_in_tests(monkeypatch):
    """Keep unrelated framework tests deterministic; typo tests opt in explicitly."""
    monkeypatch.setenv("HUMANIZER_TYPING_TYPO_PROBABILITY", "0")
