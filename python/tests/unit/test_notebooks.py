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

import json
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup

from zensical.compat import jupyter
from zensical.compat.notebook import _NotebookExtension
from zensical.config import _normalize_jupyter

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "settings",
    [
        {"include": ["*.ipynb"]},
        {"include": ["*.py"]},
        {"include": []},
        {"include": ["*.md"], "ignore": ["excluded.md"]},
    ],
)
def test_excluded_markdown_is_not_read_as_a_notebook(
    tmp_path: Path, settings: dict
) -> None:
    source = tmp_path / "excluded.md"
    source.write_text("# Ordinary Markdown\n", encoding="utf-8")
    options = json.dumps(_normalize_jupyter(settings))

    with patch("zensical.compat.jupyter.jupytext.read") as reader:
        matched = jupyter.matches(str(source), options)

    assert matched is False
    reader.assert_not_called()


@pytest.mark.parametrize(
    ("language", "expected"), [("python", True), ("julia", False)]
)
def test_included_markdown_still_requires_a_python_kernel(
    tmp_path: Path, language: str, expected: bool
) -> None:
    source = tmp_path / "notebook.md"
    source.write_text(
        "---\njupyter:\n  kernelspec:\n    display_name: Notebook\n"
        f"    language: {language}\n    name: {language}\n---\n\n# Notebook\n",
        encoding="utf-8",
    )
    options = json.dumps(_normalize_jupyter({"include": ["*.md"]}))

    assert jupyter.matches(str(source), options) is expected


def test_sanitization_restores_in_document_order(tmp_path: Path) -> None:
    extension = _NotebookExtension(
        str(tmp_path / "demo.ipynb"), {"sanitize_html": True}, "a" * 32
    )
    first = r"<pre>Unicode 🦀 and literal \1 \g&lt;name&gt;</pre>"
    second = '<script id="trusted">trusted()</script>'
    extension.fragments = {10: second, 2: first}
    foreign = f'<div id="zensical-protected-{"b" * 32}-2"></div>'
    unknown = extension.placeholder(999)
    content = (
        extension.placeholder(2)
        + extension.placeholder(10)
        + extension.placeholder(2)
        + foreign
        + unknown
        + '<script id="untrusted">unsafe()</script>'
    )

    rendered = extension.sanitize_content(content)

    assert rendered.count(first) == 2
    assert rendered.count(second) == 1
    assert rendered.index(first) < rendered.index(second)
    assert rendered.index(second) < rendered.rindex(first)
    assert foreign in rendered
    assert unknown in rendered
    page = BeautifulSoup(rendered, "html.parser")
    assert page.select_one("#untrusted") is None


def test_fragment_placeholder_literals_are_preserved(tmp_path: Path) -> None:
    extension = _NotebookExtension(
        str(tmp_path / "demo.ipynb"), {"sanitize_html": True}, "a" * 32
    )
    # A placeholder-looking string inside trusted script content is retained.
    literal = extension.placeholder(1)
    first = f"<script>const example = {literal!r};</script>"
    second = "<pre>Second cell</pre>"
    extension.fragments = {0: first, 1: second}
    content = extension.placeholder(0) + extension.placeholder(1)

    rendered = extension.sanitize_content(content)

    assert first in rendered
    assert rendered.count(second) == 1
