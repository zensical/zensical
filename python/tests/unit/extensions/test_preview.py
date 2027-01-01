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

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from tests.unit.extensions.conftest import soup
from zensical.extensions.preview import resolve

if TYPE_CHECKING:
    from markdown import Markdown

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _preview(path: str, *include: str) -> dict[str, Any]:
    """Return md-fixture params for a page with previews for some targets."""
    return {
        "config": {
            "markdown_extensions": {
                "zensical.extensions.preview": {
                    "targets": {"include": list(include)}
                },
            }
        },
        "page": {"path": path},
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "target", "expected"),
    [
        ("index.md", "page.md", "page.md"),
        ("guide/page.md", "other.md", "guide/other.md"),
        ("guide/page.md", "../index.md", "index.md"),
        ("guide/page.md", "../", ""),
        ("guide/nested/page.md", "../../", ""),
        ("index.md", "../", ""),
    ],
)
def test_resolve(source: str, target: str, expected: str) -> None:
    assert resolve(source, target) == expected


@pytest.mark.parametrize(
    "md", [_preview("guide/page.md", "*")], indirect=["md"]
)
def test_link_to_docs_directory(md: Markdown) -> None:
    html = soup(md.convert("[Home](../)"))
    a = html.select_one("a")
    assert a is not None
    assert "data-preview" not in a.attrs


@pytest.mark.parametrize(
    "md", [_preview("guide/page.md", "guide/page.md")], indirect=["md"]
)
def test_link_to_current_page(md: Markdown) -> None:
    html = soup(md.convert("[Section](#section)"))
    a = html.select_one("a")
    assert a is not None
    assert "data-preview" in a.attrs
