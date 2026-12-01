# Copyright (c) 2025-2026 Zensical and contributors

# SPDX-License-Identifier: MIT
# All contributions are certified under the DCO

# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to
# deal in the Software without restriction, including without limitation the
# rights to use, copy, modify, merge, publish, distribute, sublicense, and/or
# sell copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:

# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.

# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NON-INFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
# FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
# IN THE SOFTWARE.

"""Validate native Git authors configuration."""

from __future__ import annotations

from typing import Any

import pytest

from zensical.config import ConfigurationError, _convert_plugins


def convert(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Normalize authors settings without loading the upstream plugin."""
    project = {"extra": {"polyfills": []}, "root_dir": "."}
    plugins = [] if settings is None else [{"git-authors": settings}]
    return _convert_plugins(plugins, project)["git_authors"]["config"]


def test_presence_and_upstream_defaults() -> None:
    assert convert()["enabled"] is False

    settings = convert({})

    assert settings["enabled"] is True
    assert settings["enabled_on_serve"] is True
    assert settings["count_empty_lines"] is True
    assert settings["show_email_address"] is True
    assert settings["show_contribution"] is False
    assert settings["show_line_count"] is False
    assert settings["add_co_authors"] is False
    assert settings["fallback_to_empty"] is False
    assert settings["strict"] is True
    assert settings["href"] == "mailto:{email}"
    assert settings["sort_authors_by"] == "name"
    assert settings["authorship_threshold_percent"] == 0


@pytest.mark.parametrize(
    ("option", "value"),
    [
        ("enabled", "yes"),
        ("enabled_on_serve", 1),
        ("strict", 1),
        ("count_empty_lines", []),
        ("show_contribution", "false"),
        ("show_line_count", 0),
        ("show_email_address", "true"),
        ("add_co_authors", []),
        ("fallback_to_empty", 1),
        ("href", False),
        ("href", "{unknown}"),
        ("href", "{email.__class__}"),
        ("href", "{email!r}"),
        ("href", "{email:>10}"),
        ("href", "{"),
        ("ignore_commits", []),
        ("ignore_authors", "bot@example.org"),
        ("ignore_authors", [42]),
        ("exclude", "index.md"),
        ("exclude", [None]),
        ("sort_authors_by", "unknown"),
        ("authorship_threshold_percent", True),
        ("authorship_threshold_percent", 1.5),
        ("authorship_threshold_percent", -1),
        ("authorship_threshold_percent", 101),
        ("unknown", True),
    ],
)
def test_invalid_options_are_rejected(option: str, value: Any) -> None:
    with pytest.raises(ConfigurationError, match="git-authors"):
        convert({option: value})


@pytest.mark.parametrize("threshold", [0, 50, 100])
def test_threshold_boundaries_and_href_fields_are_accepted(
    threshold: int,
) -> None:
    settings = convert(
        {
            "authorship_threshold_percent": threshold,
            "href": "https://example.org/{name}?email={email}&literal={{name}}",
        }
    )

    assert settings["authorship_threshold_percent"] == threshold
    assert (
        settings["href"]
        == "https://example.org/{name}?email={email}&literal={{name}}"
    )
