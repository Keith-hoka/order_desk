"""The UI's message catalogues: every language says the same things."""

import json
import re
from pathlib import Path

import pytest

MESSAGES = Path("web/messages")
LOCALES = ("en", "zh-Hans", "zh-Hant")
CATALOGUES = {
    name: json.loads((MESSAGES / f"{name}.json").read_text(encoding="utf-8")) for name in LOCALES
}


@pytest.mark.parametrize("locale", ("zh-Hans", "zh-Hant"))
def test_every_message_exists_in_every_language(locale) -> None:
    assert set(CATALOGUES[locale]) == set(CATALOGUES["en"])
    assert all(text.strip() for text in CATALOGUES[locale].values())


@pytest.mark.parametrize("locale", ("zh-Hans", "zh-Hant"))
def test_translations_keep_the_placeholders(locale) -> None:
    """A dropped {count} would silently lose the number from the sentence."""
    for key, text in CATALOGUES["en"].items():
        wanted = set(re.findall(r"\{(\w+)\}", text))
        assert set(re.findall(r"\{(\w+)\}", CATALOGUES[locale][key])) == wanted, key


def test_every_check_the_api_raises_has_a_message() -> None:
    from order_desk.review.checks import WEIGHTS
    from order_desk.review.resolution import RESOLUTION_CODES

    for code in set(WEIGHTS) | RESOLUTION_CODES:
        assert f"check.{code}" in CATALOGUES["en"], code


def test_simplified_and_traditional_are_not_the_same_file() -> None:
    differing = [
        k for k in CATALOGUES["en"] if CATALOGUES["zh-Hans"][k] != CATALOGUES["zh-Hant"][k]
    ]
    assert len(differing) > 50
