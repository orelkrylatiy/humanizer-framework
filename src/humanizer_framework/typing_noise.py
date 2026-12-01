"""Small, opt-in Russian keyboard typo noise for generated text.

This is deliberately narrower than a training-data corruptor: one eligible
word can receive at most one keystroke-like error, while names, numbers and
contact details are left alone.
"""

from __future__ import annotations

import os
import random
import re
from collections.abc import Sequence
from typing import Protocol


class _RandomSource(Protocol):
    def random(self) -> float: ...

    def choice(self, values: Sequence): ...

    def choices(self, population: Sequence, weights: Sequence, k: int = 1) -> list: ...

    def randrange(self, start: int, stop: int | None = None) -> int: ...


_RUSSIAN_WORD_RE = re.compile(r"(?<!\w)[А-Яа-яЁё]{5,}(?!\w)")
_PROTECTED_RE = re.compile(
    r"https?://\S+|www\.\S+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|"
    r"\+?\d[\d\s().-]{5,}\d",
    re.IGNORECASE,
)
_ROWS = (
    ("йцукенгшщзхъ", 0.0),
    ("фывапролджэ", 0.25),
    ("ячсмитьбю", 0.75),
)


def _keyboard_neighbors() -> dict[str, tuple[str, ...]]:
    positions = {
        letter: (index + offset, row_index)
        for row_index, (row, offset) in enumerate(_ROWS)
        for index, letter in enumerate(row)
    }
    neighbors: dict[str, tuple[str, ...]] = {}
    for letter, (x, y) in positions.items():
        nearby = [
            other
            for other, (other_x, other_y) in positions.items()
            if other != letter and abs(y - other_y) <= 1 and abs(x - other_x) <= 1.25
        ]
        neighbors[letter] = tuple(nearby)
    return neighbors


_NEIGHBORS = _keyboard_neighbors()


def configured_typo_probability() -> float:
    """Read the framework-wide default, with a conservative bounded value."""
    from .env import load_env

    load_env()
    raw = os.environ.get("HUMANIZER_TYPING_TYPO_PROBABILITY", "0.1")
    try:
        probability = float(raw)
    except ValueError as exc:
        raise ValueError("HUMANIZER_TYPING_TYPO_PROBABILITY must be between 0 and 1") from exc
    if not 0.0 <= probability <= 1.0:
        raise ValueError("HUMANIZER_TYPING_TYPO_PROBABILITY must be between 0 and 1")
    return probability


def _protected_spans(text: str) -> list[tuple[int, int]]:
    return [match.span() for match in _PROTECTED_RE.finditer(text)]


def _overlaps(span: tuple[int, int], protected: list[tuple[int, int]]) -> bool:
    return any(span[0] < end and start < span[1] for start, end in protected)


def _mutate_word(word: str, rng: _RandomSource) -> str:
    lower = word.lower()
    start = 1
    stop = len(lower) - 1
    operation = rng.choices(
        ("neighbor", "swap", "delete", "repeat"),
        weights=(6, 2, 1, 1),
        k=1,
    )[0]

    if operation == "neighbor":
        positions = [index for index in range(start, stop) if _NEIGHBORS.get(lower[index])]
        if not positions:
            return word
        index = rng.choice(positions)
        replacement = rng.choice(_NEIGHBORS[lower[index]])
        result = lower[:index] + replacement + lower[index + 1 :]
    elif operation == "swap":
        positions = [index for index in range(start, stop - 1) if lower[index] != lower[index + 1]]
        if not positions:
            return word
        index = rng.choice(positions)
        result = lower[:index] + lower[index + 1] + lower[index] + lower[index + 2 :]
    elif operation == "delete":
        if len(lower) < 7:
            return word
        index = rng.randrange(start, stop)
        result = lower[:index] + lower[index + 1 :]
    else:
        index = rng.randrange(start, stop)
        result = lower[:index] + lower[index] + lower[index:]

    return result.capitalize() if word[0].isupper() else result


def inject_russian_typo(
    text: str,
    *,
    probability: float = 0.0,
    rng: _RandomSource | None = None,
    min_text_length: int = 80,
) -> str:
    """Optionally add one plausible Russian keyboard typo to a message.

    ``probability`` is a per-message probability, not a per-character rate.
    The default is off. A seeded random source can be supplied for repeatable
    tests; production uses ``SystemRandom``.
    """
    if not 0.0 <= probability <= 1.0:
        raise ValueError("probability must be between 0 and 1")
    if not text or len(text) < min_text_length or probability == 0.0:
        return text

    random_source = rng or random.SystemRandom()
    if random_source.random() >= probability:
        return text

    protected = _protected_spans(text)
    candidates = [
        match
        for match in _RUSSIAN_WORD_RE.finditer(text)
        if not _overlaps(match.span(), protected) and not match.group()[0].isupper()
    ]
    if not candidates:
        return text

    chosen = random_source.choice(candidates)
    replacement = _mutate_word(chosen.group(), random_source)
    if replacement == chosen.group():
        return text
    return text[: chosen.start()] + replacement + text[chosen.end() :]
