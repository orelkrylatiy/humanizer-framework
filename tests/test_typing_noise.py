import random

import pytest

from humanizer_framework import CommunicationFramework, MessageType, MockProvider, VoiceProfile
from humanizer_framework.presets import job_search_request
from humanizer_framework.typing_noise import configured_typo_probability, inject_russian_typo


def test_russian_typo_uses_keyboard_like_edit_and_preserves_contacts() -> None:
    text = (
        "Добрый день! Я занимался проектированием интеграций для торговой платформы, "
        "готов обсудить задачи по телефону +7 999 123-45-67 или https://t.me/example."
    )

    result = inject_russian_typo(text, probability=1.0, rng=random.Random(42))

    assert result != text
    assert "+7 999 123-45-67" in result
    assert "https://t.me/example" in result
    assert result.startswith("Добрый день!")
    assert result.endswith(".")


def test_russian_typo_is_off_by_default_and_for_short_text() -> None:
    text = "Проверяем генерацию письма для системного аналитика."

    assert inject_russian_typo(text) == text
    assert inject_russian_typo(text, probability=1.0, rng=random.Random(1)) == text


@pytest.mark.parametrize("probability", [-0.01, 1.01])
def test_russian_typo_rejects_invalid_probability(probability: float) -> None:
    with pytest.raises(ValueError, match="probability"):
        inject_russian_typo(
            "Достаточно длинный текст для тестирования опечатки.", probability=probability
        )


def test_framework_applies_global_typo_probability(monkeypatch) -> None:
    text = (
        "Добрый день! Меня зовут Илья Аграпитов, я системный аналитик. "
        "В Т-Инвестициях прорабатывал требования и интеграции для торговой платформы. "
        "Буду рад обсудить задачи на собеседовании."
    )
    monkeypatch.setenv("HUMANIZER_TYPING_TYPO_PROBABILITY", "1")
    request = job_search_request(
        channel="hh",
        message_type=MessageType.APPLICATION,
        profile="system-analyst",
        conversation=[],
        context={"source_context": "Опыт системного анализа торговой платформы."},
    )

    result = CommunicationFramework(MockProvider([text])).generate(request)

    assert result != text
    assert "Добрый день!" in result


def test_voice_profile_can_disable_global_typo_probability(monkeypatch) -> None:
    text = (
        "Добрый день! Меня зовут Илья Аграпитов, я системный аналитик. "
        "В Т-Инвестициях прорабатывал требования и интеграции для торговой платформы. "
        "Буду рад обсудить задачи на собеседовании."
    )
    monkeypatch.setenv("HUMANIZER_TYPING_TYPO_PROBABILITY", "1")
    request = job_search_request(
        channel="hh",
        message_type=MessageType.APPLICATION,
        profile="system-analyst",
        conversation=[],
        context={"source_context": "Опыт системного анализа торговой платформы."},
        voice=VoiceProfile(typo_probability=0.0),
    )

    result = CommunicationFramework(MockProvider([text])).generate(request)

    assert result == text


def test_global_typing_noise_does_not_change_slovak_messages(monkeypatch) -> None:
    text = (
        "Rozumiem, ďakujem za podrobnosti. Môžeme prejsť vaše očakávania a navrhnúť postup "
        "podľa toho, čo je teraz najdôležitejšie. Ktorá časť je pre vás momentálne najnáročnejšia?"
    )
    monkeypatch.setenv("HUMANIZER_TYPING_TYPO_PROBABILITY", "1")
    request = job_search_request(
        channel="hh",
        message_type=MessageType.CHAT_REPLY,
        profile="system-analyst",
        conversation=[],
        language="sk",
    )
    request.ask_question_override = True

    result = CommunicationFramework(MockProvider([text])).generate(request)

    assert result == text


def test_invalid_global_typo_probability_is_rejected(monkeypatch) -> None:
    monkeypatch.setenv("HUMANIZER_TYPING_TYPO_PROBABILITY", "1.5")
    with pytest.raises(ValueError, match="HUMANIZER_TYPING_TYPO_PROBABILITY"):
        configured_typo_probability()
