"""Public smoke tests for context-aware template escaping."""

from __future__ import annotations

import pytest

from tmplesc import batch_render, render


def test_html_context_escapes_markup_once() -> None:
    assert render("<p>{{ name }}</p>", {"name": "<b>"}, {}) == "<p>&lt;b&gt;</p>"


def test_attribute_context_escapes_quotes() -> None:
    assert (
        render('<a title="{{ label }}">', {"label": 'He said "hi"'}, {})
        == '<a title="He said &quot;hi&quot;">'
    )


def test_missing_variable_is_an_error() -> None:
    with pytest.raises(ValueError):
        render("{{ missing }}", {"present": 1}, {})


def test_raw_output_requires_policy_permission() -> None:
    with pytest.raises(ValueError):
        render("{{! payload }}", {"payload": "<b>"}, {"allow_raw": False})


def test_batch_items_do_not_share_data() -> None:
    results = batch_render(
        [
            {"template": "{{ value }}", "data": {"value": "alpha"}, "policy": {}},
            {"template": "{{ value }}", "data": {"value": "beta"}, "policy": {}},
        ]
    )
    assert [item["output"] for item in results] == ["alpha", "beta"]