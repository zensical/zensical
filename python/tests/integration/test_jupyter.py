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

"""Notebook pages rendered through Zensical's nbconvert pipeline."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from base64 import b64encode
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch
from urllib.parse import quote, urljoin

import pytest
from bs4 import BeautifulSoup
from yaml import safe_dump

import zensical
from zensical.compat import jupyter
from zensical.config import ConfigurationError, _normalize_jupyter

if TYPE_CHECKING:
    from bs4 import Tag


def _notebook(*, saved_output: bool) -> dict:
    return {
        "cells": [
            {
                "cell_type": "markdown",
                "id": "heading",
                "metadata": {},
                "source": ["# Notebook title\n", "\n", "## Section\n"],
            },
            {
                "cell_type": "code",
                "id": "result",
                "execution_count": 1 if saved_output else None,
                "metadata": {},
                "outputs": [
                    {
                        "output_type": "execute_result",
                        "execution_count": 1,
                        "data": {"text/plain": ["2"]},
                        "metadata": {},
                    }
                ]
                if saved_output
                else [],
                "source": ["1 + 1"],
            },
        ],
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            }
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def _build(root: Path, plugin: str, *, clean: bool = True) -> Path:
    (root / "mkdocs.yml").write_text(
        "site_name: Notebooks\n"
        "nav:\n  - Home: index.md\n  - Notebook: demo.ipynb\n"
        f"plugins:\n  - mkdocs-jupyter{plugin}\n",
        encoding="utf-8",
    )
    zensical.build(str(root / "mkdocs.yml"), {"clean": clean, "strict": True})
    return root / "site"


def _string_attribute(tag: Tag | None, name: str) -> str:
    """Read a required string attribute from an HTML element."""
    assert tag is not None
    value = tag[name]
    assert isinstance(value, str)
    return value


def _write_notebook(source: Path, notebook: dict) -> None:
    """Write a notebook in its source format, including Jupytext metadata."""
    if source.suffix == ".ipynb":
        source.write_text(json.dumps(notebook), encoding="utf-8")
    else:
        formats = pytest.importorskip("jupytext")
        node = formats.reads(json.dumps(notebook), fmt="ipynb")
        fmt = "py:percent" if source.suffix == ".py" else "md"
        formats.write(node, source, fmt=fmt)


def _metadata_project(
    root: Path,
    filename: str,
    *,
    settings: str = "",
    nav_title: str | None = None,
    inherit_metadata: bool = False,
) -> Path:
    """Create a project exposing page facts for metadata assertions."""
    overrides = root / "overrides"
    overrides.mkdir(exist_ok=True)
    (overrides / "main.html").write_text(
        '{{ {"title": page.title, "meta": page.meta, '
        '"content": page.content} | tojson }}',
        encoding="utf-8",
    )
    nav = f"nav:\n  - {nav_title}: {filename}\n" if nav_title else ""
    inherited = "  - meta\n" if inherit_metadata else ""
    config = root / "mkdocs.yml"
    config.write_text(
        f"site_name: Metadata\n{nav}"
        "theme:\n  name: material\n  custom_dir: overrides\n"
        f"plugins:\n{inherited}  - mkdocs-jupyter:\n"
        f"      cache_dir: {root / 'cache'}\n{settings}",
        encoding="utf-8",
    )
    return config


def _site_markdown_project(
    root: Path, notebook: dict, filename: str = "demo.ipynb"
) -> tuple[Path, dict]:
    """Create a notebook project with a distinct site Markdown configuration."""
    docs = root / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        '# Home\n\n<div markdown="1">**ordinary raw HTML**</div>\n',
        encoding="utf-8",
    )
    (docs / "target.md").write_text("# Target\n\n## There\n", encoding="utf-8")
    _write_notebook(docs / filename, notebook)
    settings = {
        "site_name": "Notebook Markdown",
        "markdown_extensions": [
            "admonition",
            "attr_list",
            {"toc": {"separator": "_", "permalink": False, "toc_depth": "2-6"}},
        ],
        "plugins": {
            "mkdocs-jupyter": {
                "markdown_cell_processor": "mkdocs",
                "cache_dir": str(root / "cache"),
            }
        },
    }
    config = root / "mkdocs.yml"
    config.write_text(safe_dump(settings), encoding="utf-8")
    return config, settings


@pytest.mark.parametrize("extension", ["ipynb", "py", "md"])
@pytest.mark.parametrize("processor", ["jupyter", "mkdocs"])
def test_notebook_markdown_cell_processors(
    tmp_path: Path, extension: str, processor: str
) -> None:
    # Site extensions, reference definitions, and heading IDs are shared across
    # cells.
    notebook = _notebook(saved_output=True)
    notebook["cells"][0]["source"] = [
        '# Site **title**\n\n!!! note "Site extension"\n    Notebook note.\n\n',
        "## Repeated heading\n\n[Across cells][later]\n",
    ]
    notebook["cells"].append(
        {
            "cell_type": "markdown",
            "id": "later",
            "metadata": {},
            "source": ["## Repeated heading\n\n[later]: target.md#there\n"],
        }
    )
    filename = f"demo.{extension}"
    config, settings = _site_markdown_project(tmp_path, notebook, filename)
    settings["plugins"]["mkdocs-jupyter"]["markdown_cell_processor"] = processor
    config.write_text(safe_dump(settings), encoding="utf-8")

    zensical.build(str(config), {"clean": True, "strict": True})

    html = (tmp_path / "site/demo/index.html").read_text("utf-8")
    page = BeautifulSoup(html, "html.parser")
    content = page.select_one(".jupyter-wrapper")
    assert content is not None
    assert content.select_one(".jp-CodeCell") is not None
    if extension == "ipynb":
        output = content.select_one(".jp-OutputArea-output")
        assert output is not None
        assert output.get_text(strip=True) == "2"
    if processor == "mkdocs":
        note = content.select_one(".admonition.note")
        assert note is not None
        assert "Notebook note." in note.get_text()
        assert [_string_attribute(h, "id") for h in content.select("h2")] == [
            "repeated_heading",
            "repeated_heading_1",
        ]
        links = {
            link.get_text(): _string_attribute(link, "href")
            for link in content.select("a[href]")
        }
        assert links["Across cells"] == "../target/#there"
        toc = page.select(".md-nav--secondary a[href]")
        expected_anchors = {"#repeated_heading", "#repeated_heading_1"}
        assert {link["href"] for link in toc} >= expected_anchors
    else:
        assert content.select_one(".admonition") is None
        assert "!!! note" in content.get_text()
        assert [_string_attribute(h, "id") for h in content.select("h2")] == [
            "repeated-heading",
            "repeated-heading_1",
        ]
    assert page.title is not None
    assert page.title.get_text() == "Site title - Notebook Markdown"
    assert "data-zensical-attachments" not in html
    assert "zensical:notebook-html" not in html

    # Notebook-only Markdown extensions must not be added to ordinary pages.
    home = (tmp_path / "site/index.html").read_text("utf-8")
    assert "**ordinary raw HTML**" in home


def test_site_markdown_refreshes_cached_notebooks(tmp_path: Path) -> None:
    # Macros are rendered freshly. Literal code and outputs must be preserved.
    notebook = _notebook(saved_output=True)
    notebook["cells"][0]["source"] = [
        "# {{ message }}\n\nValue: {{ message }}\nLine two\n"
    ]
    notebook["cells"][1]["source"] = ["print('{{ message }}')"]
    notebook["cells"][1]["outputs"] = [
        {
            "output_type": "display_data",
            "metadata": {},
            "data": {
                "text/html": (
                    '<div id="rich-output">'
                    '<h2 id="output-heading">{{ message }}</h2>'
                    "<p>**literal output**</p></div>"
                )
            },
        }
    ]
    config, settings = _site_markdown_project(tmp_path, notebook)
    settings["plugins"]["macros"] = {}
    settings["extra"] = {"message": "FIRST"}
    config.write_text(safe_dump(settings), encoding="utf-8")
    zensical.build(str(config), {"clean": True, "strict": True})

    # Both the site configuration and Markdown extensions can change on a hit.
    settings["extra"]["message"] = "SECOND"
    settings["markdown_extensions"].append("nl2br")
    config.write_text(safe_dump(settings), encoding="utf-8")
    with patch("zensical.compat.notebook.render") as converter:
        zensical.build(str(config), {"clean": False, "strict": True})
        converter.assert_not_called()

    html = (tmp_path / "site/demo/index.html").read_text("utf-8")
    page = BeautifulSoup(html, "html.parser")
    content = page.select_one(".jupyter-wrapper")
    assert content is not None
    markdown_cell = content.select_one(".jp-MarkdownCell")
    assert markdown_cell is not None
    assert "Value: SECOND" in markdown_cell.get_text()
    assert markdown_cell.select_one("br") is not None
    assert page.title is not None
    assert page.title.get_text() == "SECOND - Notebook Markdown"
    code = content.select_one(".jp-CodeCell")
    assert code is not None
    input_code = code.select_one(".jp-InputArea pre")
    assert input_code is not None
    assert input_code.get_text(strip=True) == "print('{{ message }}')"
    output = content.select_one("#rich-output")
    assert output is not None
    assert output.get_text() == "{{ message }}**literal output**"
    assert "#output-heading" not in {
        link["href"] for link in page.select(".md-nav--secondary a[href]")
    }
    assert "zensical:notebook-html" not in html


def test_site_markdown_supports_mkdocstrings(tmp_path: Path) -> None:
    notebook = _notebook(saved_output=True)
    notebook["cells"][0]["source"] = ["# Notebook\n\n[Target][sample.Target]\n"]
    notebook["cells"].append(
        {
            "cell_type": "markdown",
            "id": "api",
            "metadata": {},
            "source": ["::: sample.Target\n"],
        }
    )
    config, settings = _site_markdown_project(tmp_path, notebook)
    (tmp_path / "sample.py").write_text(
        'class Target:\n    """First documentation."""\n', encoding="utf-8"
    )
    settings["plugins"]["mkdocstrings"] = {
        "handlers": {
            "python": {
                "paths": ["."],
                "options": {
                    "show_root_heading": True,
                    "show_source": False,
                },
            }
        },
    }
    config.write_text(safe_dump(settings), encoding="utf-8")
    zensical.build(str(config), {"clean": True, "strict": True})

    # Handler output and references must be rebuilt from cached nbconvert HTML.
    (tmp_path / "sample.py").write_text(
        'class Target:\n    """Updated documentation."""\n', encoding="utf-8"
    )
    with patch("zensical.compat.notebook.render") as converter:
        zensical.build(str(config), {"clean": False, "strict": True})
        converter.assert_not_called()

    html = (tmp_path / "site/demo/index.html").read_text("utf-8")
    page = BeautifulSoup(html, "html.parser")
    target = page.select_one(".autorefs[href]")
    target_url = _string_attribute(target, "href")
    resolved_url = urljoin("https://example.test/demo/", target_url)
    assert resolved_url == "https://example.test/demo/#sample.Target"
    assert page.select_one('[id="sample.Target"]') is not None
    assert "Updated documentation." in html
    assert "First documentation." not in html
    assert "::: sample.Target" not in html


@pytest.mark.parametrize("extension", ["ipynb", "py", "md"])
@pytest.mark.parametrize("metadata_only", [False, True])
def test_notebook_frontmatter_is_available_as_page_metadata(
    tmp_path: Path, extension: str, metadata_only: bool
) -> None:
    # Metadata is supplied by the first Markdown cell after a code cell.
    docs = tmp_path / "docs"
    docs.mkdir()
    notebook = _notebook(saved_output=False)
    heading = notebook["cells"][0]
    frontmatter = (
        "---\ntitle: Metadata title\ndescription: Notebook description\n"
        "hide: [toc]\nsearch:\n  exclude: true\n"
        "custom:\n  enabled: true\n  count: 2\n  items: [one, two]\n---"
    )
    heading["source"] = [frontmatter]
    notebook["cells"].reverse()
    if metadata_only:
        notebook["cells"].append(
            {
                "cell_type": "markdown",
                "id": "body",
                "metadata": {},
                "source": ["# Content heading\n\nNotebook body\n"],
            }
        )
    else:
        heading["source"].append("\n\n# Content heading\n\nNotebook body\n")
    source = docs / f"demo.{extension}"
    _write_notebook(source, notebook)
    config = _metadata_project(
        tmp_path, source.name, settings="      include_source: true\n"
    )

    zensical.build(str(config), {"clean": True, "strict": False})

    output = tmp_path / "site/demo/index.html"
    page = json.loads(output.read_text("utf-8"))
    assert page["title"] == "Metadata title"
    assert page["meta"] == {
        "title": "Metadata title",
        "description": "Notebook description",
        "hide": ["toc"],
        "search": {"exclude": True},
        "custom": {"enabled": True, "count": 2, "items": ["one", "two"]},
    }
    content = BeautifulSoup(page["content"], "html.parser")
    headings = content.select("h1")
    assert [heading.get_text(strip=True) for heading in headings] == [
        "Content heading¶"
    ]
    assert "Notebook body" in content.get_text()
    assert "Metadata title" not in content.get_text()
    assert "exclude:" not in content.get_text()
    download = tmp_path / "site/demo" / source.name
    assert download.read_bytes() == source.read_bytes()

    # Search exclusion must be applied before search facts are collected.
    search = json.loads((tmp_path / "site/search.json").read_text("utf-8"))
    assert search["items"] == []


@pytest.mark.parametrize(
    ("frontmatter", "nav_title", "ignore_h1", "expected"),
    [
        ("title: Metadata title", None, False, "Metadata title"),
        ("title: Metadata title", "Navigation", False, "Navigation"),
        ("title: Metadata title", None, True, "Metadata title"),
        ("description: Description", None, False, "Notebook title"),
        ("description: Description", None, True, "Demo"),
        ("title: null", None, False, "Notebook title"),
        ("", None, False, "Notebook title"),
        ("", None, True, "Demo"),
    ],
)
@pytest.mark.parametrize("processor", ["jupyter", "mkdocs"])
def test_notebook_metadata_title_precedence(
    tmp_path: Path,
    frontmatter: str,
    nav_title: str | None,
    ignore_h1: bool,
    expected: str,
    processor: str,
) -> None:
    # Navigation and metadata titles take precedence over the optional H1.
    docs = tmp_path / "docs"
    docs.mkdir()
    notebook = _notebook(saved_output=False)
    notebook["cells"][0]["source"].insert(0, f"---\n{frontmatter}\n---\n")
    _write_notebook(docs / "demo.ipynb", notebook)
    config = _metadata_project(
        tmp_path,
        "demo.ipynb",
        nav_title=nav_title,
        settings=(
            f"      ignore_h1_titles: {str(ignore_h1).lower()}\n"
            f"      markdown_cell_processor: {processor}\n"
        ),
    )

    zensical.build(str(config), {"clean": True, "strict": False})

    page = json.loads((tmp_path / "site/demo/index.html").read_text("utf-8"))
    assert page["title"] == expected


@pytest.mark.parametrize(
    "frontmatter",
    [
        "---\ntitle: Never closed\n",
        "---\n- a list\n---\n",
        "---\ntitle: [broken\n---\n",
    ],
)
def test_invalid_notebook_metadata_is_reported(
    tmp_path: Path, frontmatter: str
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    notebook = _notebook(saved_output=False)
    notebook["cells"][0]["source"] = [frontmatter]
    _write_notebook(docs / "demo.ipynb", notebook)
    config = _metadata_project(tmp_path, "demo.ipynb")

    with pytest.raises(RuntimeError) as caught:
        zensical.build(str(config), {"clean": True, "strict": False})

    assert "demo.ipynb" in str(caught.value)
    assert "metadata" in str(caught.value).lower()


def test_notebook_metadata_merges_with_inherited_metadata(
    tmp_path: Path,
) -> None:
    # Page metadata is merged after inherited maps and lists.
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / ".meta.yml").write_text(
        "title: Inherited\nitems: [inherited]\ncustom:\n  inherited: true\n",
        encoding="utf-8",
    )
    notebook = _notebook(saved_output=False)
    notebook["cells"][0]["source"].insert(
        0, "---\ntitle: Local\nitems: [local]\ncustom:\n  local: true\n---\n"
    )
    source = docs / "demo.ipynb"
    _write_notebook(source, notebook)
    config = _metadata_project(tmp_path, source.name, inherit_metadata=True)

    zensical.build(str(config), {"clean": True, "strict": False})

    page = json.loads((tmp_path / "site/demo/index.html").read_text("utf-8"))
    assert page["title"] == "Local"
    assert page["meta"] == {
        "title": "Local",
        "items": ["inherited", "local"],
        "custom": {"inherited": True, "local": True},
    }


@pytest.mark.parametrize(
    "first_cell",
    ["Introduction\n", "```yaml\n---\ntitle: YAML example\n---\n```\n"],
)
def test_notebook_metadata_is_limited_to_first_markdown_cell(
    tmp_path: Path, first_cell: str
) -> None:
    # YAML examples and frontmatter in later cells are retained as content.
    notebook = _notebook(saved_output=False)
    notebook["cells"][0]["source"] = [first_cell]
    notebook["cells"].append(
        {
            "cell_type": "markdown",
            "id": "later",
            "metadata": {},
            "source": ["---\ntitle: Later cell\n---\n\n# Later heading\n"],
        }
    )
    source = tmp_path / "demo.ipynb"
    _write_notebook(source, notebook)
    options = json.dumps(_normalize_jupyter({"cache": False}))

    assert jupyter.front_matter(str(source)) is None
    rendered = jupyter.render(str(source), options)

    content = BeautifulSoup(rendered["content"], "html.parser").get_text()
    assert "Later cell" in content
    if "YAML example" in first_cell:
        assert "YAML example" in content


def test_notebook_metadata_survives_cell_removal(tmp_path: Path) -> None:
    # Page metadata is read before a tagged Markdown cell is removed.
    docs = tmp_path / "docs"
    docs.mkdir()
    notebook = _notebook(saved_output=False)
    notebook["cells"][0]["source"] = [
        "---\ntitle: Metadata title\n---\n# Hidden heading\n"
    ]
    notebook["cells"][0]["metadata"]["tags"] = ["hide-cell"]
    notebook["cells"].append(
        {
            "cell_type": "markdown",
            "id": "visible",
            "metadata": {},
            "source": ["# Visible heading\n"],
        }
    )
    _write_notebook(docs / "demo.ipynb", notebook)
    config = _metadata_project(
        tmp_path,
        "demo.ipynb",
        settings=(
            "      remove_tag_config:\n        remove_cell_tags: [hide-cell]\n"
        ),
    )

    zensical.build(str(config), {"clean": True, "strict": False})

    page = json.loads((tmp_path / "site/demo/index.html").read_text("utf-8"))
    assert page["title"] == "Metadata title"
    assert "Visible heading" in page["content"]
    assert "Hidden heading" not in page["content"]
    assert "Metadata title" not in page["content"]


def test_cached_notebook_page_metadata_is_refreshed(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    inherited = docs / ".meta.yml"
    inherited.write_text("description: First description\n", encoding="utf-8")
    notebook = _notebook(saved_output=False)
    notebook["cells"][0]["source"].insert(0, "---\ntitle: First title\n---\n")
    source = docs / "demo.ipynb"
    _write_notebook(source, notebook)
    config = _metadata_project(tmp_path, source.name, inherit_metadata=True)
    output = tmp_path / "site/demo/index.html"
    options = {"clean": False, "strict": False}
    zensical.build(str(config), options)

    # Inherited metadata is resolved even when notebook HTML is cached.
    inherited.write_text("description: Second description\n", encoding="utf-8")
    with patch("zensical.compat.notebook.render") as converter:
        zensical.build(str(config), options)
        converter.assert_not_called()

    page = json.loads(output.read_text("utf-8"))
    assert page["meta"]["description"] == "Second description"
    assert page["title"] == "First title"

    # Editing local metadata invalidates the notebook conversion cache.
    notebook["cells"][0]["source"][0] = "---\ntitle: Second title\n---\n"
    _write_notebook(source, notebook)
    zensical.build(str(config), options)

    page = json.loads(output.read_text("utf-8"))
    assert page["title"] == "Second title"
    assert "Second title" not in page["content"]


def test_saved_notebook_is_page_with_toc_and_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("# Home\n", encoding="utf-8")
    (docs / "demo.ipynb").write_text(
        json.dumps(_notebook(saved_output=True)), encoding="utf-8"
    )
    site = _build(tmp_path, "")
    content = (site / "demo" / "index.html").read_text("utf-8")
    assert "jupyter-wrapper" in content
    page = BeautifulSoup(content, "html.parser")
    code = page.select_one(".jp-CodeCell .highlight.copy > pre > code")
    assert code is not None
    assert code.get_text().strip() == "1 + 1"
    assert code.find("span") is not None
    assert page.select_one(".notebook-copy, .clipboard-copy-txt") is None
    for selector, direction in (
        (".jp-InputPrompt", "In"),
        (".jp-OutputPrompt", "Out"),
    ):
        prompt = page.select_one(selector)
        assert prompt is not None
        assert prompt.get_text() == f"{direction} [1]"
        label = prompt.select_one(".md-visually-hidden")
        assert label is not None
        assert label.get_text(strip=True) == direction
    assert "Notebook title" in content
    # Explicit navigation labels keep the same precedence as other pages.
    assert "<title>Notebook - Notebooks</title>" in content
    assert 'href="#section"' in content
    assert ">2<" in content
    assert not (site / "demo.ipynb").exists()
    assert not (site / "demo" / "demo.ipynb").exists()


@pytest.mark.parametrize("processor", ["jupyter", "mkdocs"])
def test_notebook_code_markup(tmp_path: Path, processor: str) -> None:
    notebook = _notebook(saved_output=False)
    cell = notebook["cells"][1]
    cell["source"] = ['print("<tag> & text")']
    cell["metadata"]["tags"] = ["sample"]
    notebook["cells"].append(
        {
            **cell,
            "id": "blank",
            "source": ["   "],
            "outputs": [
                {"output_type": "stream", "name": "stdout", "text": ["saved"]}
            ],
        }
    )
    config, settings = _site_markdown_project(tmp_path, notebook, "demo.ipynb")
    settings["plugins"]["mkdocs-jupyter"].update(
        markdown_cell_processor=processor,
        highlight_extra_classes="extra no-copy",
    )
    config.write_text(safe_dump(settings), encoding="utf-8")
    zensical.build(str(config), {"clean": True, "strict": True})

    html = (tmp_path / "site/demo/index.html").read_text("utf-8")
    page = BeautifulSoup(html, "html.parser")
    assert page.select_one(".jp-MarkdownCell .jp-InputPrompt") is None
    source, blank = page.select(".jp-CodeCell")
    code = source.select_one(".highlight.extra.no-copy > pre > code")
    assert code is not None
    assert code.get_text().strip() == cell["source"][0]
    assert source.select_one(".copy") is None
    assert source.select_one(".cell-tag") is not None
    prompt = source.select_one(".jp-InputPrompt")
    assert prompt is not None
    assert prompt.get_text().replace("\xa0", " ") == "In [ ]"

    # The input is empty, but the saved stream and its empty prompt remain.
    assert blank.select_one(".jp-Cell-inputWrapper") is None
    assert "saved" in blank.get_text()
    stream = blank.select_one(".jp-OutputPrompt")
    assert stream is not None
    assert not stream.contents


@pytest.mark.parametrize("cache", [False, True])
@pytest.mark.parametrize("processor", ["jupyter", "mkdocs"])
def test_notebook_images_use_cell_attachments(
    tmp_path: Path, cache: bool, processor: str
) -> None:
    # The same attachment name is used for different images in separate cells.
    png = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlE"
        "QVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=="
    )
    gif = "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
    svg = b64encode(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>'
    ).decode("ascii")
    attachments = [
        ("image/png", png),
        ("image/gif", gif),
        ("image/svg+xml", svg),
    ]
    notebook = _notebook(saved_output=False)
    notebook["cells"] = []
    for index, (mime_type, data) in enumerate(attachments):
        notebook["cells"].append(
            {
                "cell_type": "markdown",
                "id": f"image-{index}",
                "metadata": {},
                "source": [
                    "# Pictures\n\n",
                    f'![Image {index}](attachment:picture "Caption")\n',
                ],
                "attachments": {"picture": {mime_type: data}},
            }
        )

    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("# Home\n", encoding="utf-8")
    source = docs / "demo.ipynb"
    source.write_text(json.dumps(notebook), encoding="utf-8")
    options = (
        f":\n      cache: {str(cache).lower()}\n"
        f"      markdown_cell_processor: {processor}\n"
        f"      cache_dir: {tmp_path / 'cache'}"
    )

    site = _build(tmp_path, options)

    page_html = (site / "demo/index.html").read_text("utf-8")
    page = BeautifulSoup(page_html, "html.parser")
    images = page.select(".jupyter-wrapper img")
    assert [image["src"] for image in images] == [
        f"data:{mime_type};base64,{data}" for mime_type, data in attachments
    ]
    assert [image["alt"] for image in images] == [
        "Image 0",
        "Image 1",
        "Image 2",
    ]
    assert [image["title"] for image in images] == ["Caption"] * 3
    headings = page.select(".jupyter-wrapper h1")
    assert [heading["id"] for heading in headings] == [
        "pictures",
        "pictures_1",
        "pictures_2",
    ]

    if cache:
        # A cached page must be refreshed when attachment bytes are changed.
        notebook["cells"][0]["attachments"]["picture"] = {"image/svg+xml": svg}
        source.write_text(json.dumps(notebook), encoding="utf-8")

        _build(tmp_path, options, clean=False)

        updated_html = (site / "demo/index.html").read_text("utf-8")
        updated = BeautifulSoup(updated_html, "html.parser")
        images = updated.select(".jupyter-wrapper img")
        assert [image["src"] for image in images] == [
            f"data:image/svg+xml;base64,{svg}",
            f"data:image/gif;base64,{gif}",
            f"data:image/svg+xml;base64,{svg}",
        ]


def test_notebook_attachments_are_not_shared_between_cells(
    tmp_path: Path,
) -> None:
    converter = pytest.importorskip("nbconvert.filters.markdown_mistune")
    gif = "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"

    # The attachment must first be resolved successfully in its own cell.
    notebook = _notebook(saved_output=False)
    notebook["cells"] = [
        {
            "cell_type": "markdown",
            "id": "with-attachment",
            "metadata": {},
            "source": ["![Image](attachment:picture)\n"],
            "attachments": {"picture": {"image/gif": gif}},
        },
    ]
    source = tmp_path / "demo.ipynb"
    source.write_text(json.dumps(notebook), encoding="utf-8")
    options = json.dumps(_normalize_jupyter({"cache": False}))
    rendered = jupyter.render(str(source), options)
    page = BeautifulSoup(rendered["content"], "html.parser")
    image = page.select_one("img")
    assert _string_attribute(image, "src") == f"data:image/gif;base64,{gif}"

    # That attachment must not be resolved in a cell with no attachments.
    notebook["cells"].append(
        {
            "cell_type": "markdown",
            "id": "without-attachment",
            "metadata": {},
            "source": ["![Missing](attachment:picture)\n"],
        }
    )
    source.write_text(json.dumps(notebook), encoding="utf-8")

    with pytest.raises(
        converter.InvalidNotebook, match="missing attachment: picture"
    ):
        jupyter.render(str(source), options)


def test_source_and_data_files_are_published_beside_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("# Home\n", encoding="utf-8")
    source = json.dumps(_notebook(saved_output=True))
    (docs / "demo.ipynb").write_text(source, encoding="utf-8")
    (docs / "data.txt").write_text("sample data", encoding="utf-8")
    site = _build(
        tmp_path,
        ":\n      include_source: true\n"
        "      data_files:\n        demo.ipynb: [docs/data.txt]",
    )
    assert (site / "demo" / "demo.ipynb").read_text("utf-8") == source
    assert (site / "demo" / "docs" / "data.txt").read_text(
        "utf-8"
    ) == "sample data"


def test_jupytext_markdown_and_python_become_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "# Home\n\n[Python](script.py)\n\n[Markdown](text.md)\n",
        encoding="utf-8",
    )
    (docs / "demo.ipynb").write_text(
        json.dumps(_notebook(saved_output=True)), encoding="utf-8"
    )
    (docs / "script.py").write_text(
        "# %% [markdown]\n# # Python notebook\n# %%\n1 + 1\n",
        encoding="utf-8",
    )
    (docs / "text.md").write_text(
        "---\njupyter:\n  kernelspec:\n    display_name: Python 3\n"
        "    language: python\n    name: python3\n---\n"
        "# Markdown notebook\n",
        encoding="utf-8",
    )
    site = _build(tmp_path, "")
    for name in ("script", "text"):
        assert "jupyter-wrapper" in (site / name / "index.html").read_text(
            "utf-8"
        )

    # Links from ordinary Markdown are resolved to admitted notebook routes.
    home_html = (site / "index.html").read_text("utf-8")
    home = BeautifulSoup(home_html, "html.parser")
    links = {
        link.get_text(): _string_attribute(link, "href")
        for link in home.select(".md-content a[href]")
    }
    assert links["Python"] == "script/"
    assert links["Markdown"] == "text/"


def test_index_notebook_uses_homepage_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.ipynb").write_text(
        json.dumps(_notebook(saved_output=True)), encoding="utf-8"
    )
    (tmp_path / "mkdocs.yml").write_text(
        "site_name: Notebook home\nplugins:\n  - mkdocs-jupyter\n",
        encoding="utf-8",
    )
    zensical.build(
        str(tmp_path / "mkdocs.yml"), {"clean": True, "strict": True}
    )
    assert "jupyter-wrapper" in (tmp_path / "site" / "index.html").read_text(
        "utf-8"
    )


def test_notebook_url_includes_site_base_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "demo.ipynb").write_text(
        json.dumps(_notebook(saved_output=True)), encoding="utf-8"
    )
    overrides = tmp_path / "overrides"
    overrides.mkdir()
    (overrides / "main.html").write_text(
        '{% extends "base.html" %}'
        '{% block content %}<a href="{{ page.nb_url }}">Download</a>'
        "{{ super() }}{% endblock %}",
        encoding="utf-8",
    )
    (tmp_path / "mkdocs.yml").write_text(
        "site_name: Notebooks\n"
        "site_url: https://example.com/docs/\n"
        "theme:\n  name: material\n  custom_dir: overrides\n"
        "plugins:\n  - mkdocs-jupyter:\n      include_source: true\n",
        encoding="utf-8",
    )
    zensical.build(
        str(tmp_path / "mkdocs.yml"), {"clean": True, "strict": True}
    )
    page = (tmp_path / "site" / "demo" / "index.html").read_text("utf-8")
    assert 'href="/docs/demo/demo.ipynb"' in page
    assert (tmp_path / "site" / "demo" / "demo.ipynb").is_file()


@pytest.mark.parametrize("processor", ["jupyter", "mkdocs"])
def test_execute_refreshes_missing_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, processor: str
) -> None:
    monkeypatch.chdir(tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("# Home\n", encoding="utf-8")
    (docs / "demo.ipynb").write_text(
        json.dumps(_notebook(saved_output=False)), encoding="utf-8"
    )
    site = _build(
        tmp_path,
        ": {execute: true, allow_errors: false, cache: false,"
        f" markdown_cell_processor: {processor}}}",
    )
    assert ">2<" in (site / "demo" / "index.html").read_text("utf-8")


def test_custom_cache_hits_and_evicts_stale_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("# Home\n", encoding="utf-8")
    source = docs / "demo.ipynb"
    source.write_text(
        json.dumps(_notebook(saved_output=True)), encoding="utf-8"
    )
    cache = tmp_path / ".cache" / "custom-notebooks"
    options = ":\n      cache_dir: .cache/custom-notebooks"

    _build(tmp_path, options)
    first = next(cache.glob("*.json"))
    assert len(list(cache.glob("*.json"))) == 1

    with patch("zensical.compat.notebook.render") as converter:
        _build(tmp_path, options, clean=False)
        converter.assert_not_called()
    assert first.exists()

    changed = _notebook(saved_output=True)
    changed["cells"][0]["source"] = ["# Changed notebook title\n"]
    source.write_text(json.dumps(changed), encoding="utf-8")
    _build(tmp_path, options, clean=False)
    assert not first.exists()
    assert len(list(cache.glob("*.json"))) == 1


@pytest.mark.parametrize("processor", ["jupyter", "mkdocs"])
@pytest.mark.parametrize("absolute", [False, True])
@pytest.mark.parametrize("extension", ["ipynb", "py", "md"])
def test_custom_notebook_templates(
    tmp_path: Path,
    processor: str,
    absolute: bool,
    extension: str,
) -> None:
    # A same-named custom template extends the bundled template. Its local
    # includes and assets must be resolved from its own directory.
    notebook = _notebook(saved_output=True)
    notebook["cells"][0]["source"].insert(0, "---\ntitle: Template page\n---\n")
    config, settings = _site_markdown_project(
        tmp_path, notebook, f"demo.{extension}"
    )
    overrides = tmp_path / "overrides"
    parts = overrides / "parts"
    parts.mkdir(parents=True)
    template = overrides / "notebook.html.j2"
    template.write_text(
        '{% extends "mkdocs_html/notebook.html.j2" %}\n'
        "{% block header %}{{ super() }}"
        '{{ resources.include_css("custom.css") }}{% endblock %}\n'
        '{% block output_group %}<details id="custom-output">'
        '{% include "parts/summary.html.j2" %}'
        "{{ super() }}</details>{% endblock %}\n",
        encoding="utf-8",
    )
    summary = parts / "summary.html.j2"
    summary.write_text("<summary>FIRST summary</summary>", encoding="utf-8")
    style = overrides / "custom.css"
    style.write_text(".custom-output { color: #abc123; }", encoding="utf-8")
    custom_path = template if absolute else template.relative_to(tmp_path)
    options = settings["plugins"]["mkdocs-jupyter"]
    options.update(
        custom_template=str(custom_path),
        markdown_cell_processor=processor,
        no_prompt=True,
    )
    config.write_text(safe_dump(settings), encoding="utf-8")

    zensical.build(str(config), {"clean": True, "strict": True})

    destination = tmp_path / "site/demo/index.html"
    html = destination.read_text("utf-8")
    page = BeautifulSoup(html, "html.parser")
    heading = page.select_one(".jupyter-wrapper h1")
    assert heading is not None
    assert heading.get_text(strip=True).startswith("Notebook title")
    assert page.title is not None
    assert page.title.get_text() == "Template page - Notebook Markdown"
    assert page.select_one('.md-nav--secondary a[href="#section"]') is not None
    assert page.select_one(".jp-InputPrompt, .jp-OutputPrompt") is None
    assert page.select_one(".jp-CodeCell .highlight.copy > pre > code")
    assert "#abc123" in html
    assert page.select_one(".jp-CodeCell") is not None
    if extension == "ipynb":
        assert "FIRST summary" in html
        output = page.select_one("#custom-output .jp-OutputArea-output")
        assert output is not None
        assert output.get_text(strip=True) == "2"
    assert not list((tmp_path / "cache").glob("*.json"))

    # Edits to the template, an include, and a local asset must be reflected
    # without any notebook or configuration changes, even with cache enabled.
    template.write_text(
        template.read_text("utf-8").replace("custom-output", "updated-output"),
        encoding="utf-8",
    )
    summary.write_text("<summary>SECOND summary</summary>", encoding="utf-8")
    style.write_text(".custom-output { color: #def456; }", encoding="utf-8")

    zensical.build(str(config), {"clean": False, "strict": True})

    updated = destination.read_text("utf-8")
    assert "#def456" in updated
    assert "#abc123" not in updated
    if extension == "ipynb":
        assert 'id="updated-output"' in updated
        assert "SECOND summary" in updated
        assert "FIRST summary" not in updated
    assert not list((tmp_path / "cache").glob("*.json"))


@pytest.mark.parametrize("name", ["missing.html.j2", "directory"])
def test_invalid_notebook_template_path(tmp_path: Path, name: str) -> None:
    (tmp_path / "directory").mkdir()

    with pytest.raises(ConfigurationError, match="must be a file"):
        _normalize_jupyter({"custom_template": name}, root=str(tmp_path))


def test_custom_templates_rerun_notebooks(tmp_path: Path) -> None:
    # Conversion caching is bypassed with custom templates, so changes to a
    # notebook's external input must be read by execution on the next build.
    notebook = _notebook(saved_output=False)
    notebook["cells"][1]["source"] = [
        "from pathlib import Path\nprint(Path('data.txt').read_text())"
    ]
    source = tmp_path / "demo.ipynb"
    _write_notebook(source, notebook)
    data = tmp_path / "data.txt"
    data.write_text("FIRST", encoding="utf-8")
    template = tmp_path / "custom.html.j2"
    template.write_text(
        '{% extends "mkdocs_html/notebook.html.j2" %}', encoding="utf-8"
    )
    settings = _normalize_jupyter(
        {
            "execute": True,
            "allow_errors": False,
            "custom_template": str(template),
            "cache_dir": str(tmp_path / "cache"),
        }
    )

    initial = jupyter.render(str(source), json.dumps(settings))
    data.write_text("SECOND", encoding="utf-8")
    rebuilt = jupyter.render(str(source), json.dumps(settings))

    assert "FIRST" in initial["content"]
    assert "SECOND" in rebuilt["content"]
    assert "FIRST" not in rebuilt["content"]
    assert not list((tmp_path / "cache").glob("*.json"))


@pytest.mark.parametrize("processor", ["jupyter", "mkdocs"])
@pytest.mark.parametrize("theme", ["", "light", "dark"])
def test_notebook_dark_palette_options(
    tmp_path: Path,
    processor: str,
    theme: str,
) -> None:
    # Theme detection settings must reach the UI intact, including CSS quotes
    # and characters that require escaping in an HTML attribute.
    config, settings = _site_markdown_project(
        tmp_path, _notebook(saved_output=True)
    )
    selector = 'html[data-mode="dark"], .dark[data-label="A&B"]'
    options = settings["plugins"]["mkdocs-jupyter"]
    options.update(
        markdown_cell_processor=processor,
        theme=theme,
        dark_scheme="midnight",
        dark_selector=selector,
    )
    config.write_text(safe_dump(settings), encoding="utf-8")

    zensical.build(str(config), {"clean": True, "strict": True})

    destination = tmp_path / "site/demo/index.html"
    page = BeautifulSoup(destination.read_text("utf-8"), "html.parser")
    wrapper = page.select_one(".jupyter-wrapper")
    assert _string_attribute(wrapper, "data-jupyter-theme") == theme
    assert _string_attribute(wrapper, "data-jupyter-dark-scheme") == "midnight"
    assert _string_attribute(wrapper, "data-jupyter-dark-selector") == selector
    assert _string_attribute(wrapper, "data-jp-theme-light") == (
        "false" if theme == "dark" else "true"
    )

    # Reusing a conversion must not conceal changes to either detection option.
    options.update(dark_scheme="night", dark_selector="body.night")
    config.write_text(safe_dump(settings), encoding="utf-8")

    zensical.build(str(config), {"clean": False, "strict": True})

    updated = BeautifulSoup(destination.read_text("utf-8"), "html.parser")
    wrapper = updated.select_one(".jupyter-wrapper")
    assert _string_attribute(wrapper, "data-jupyter-dark-scheme") == "night"
    selector = _string_attribute(wrapper, "data-jupyter-dark-selector")
    assert selector == "body.night"


@pytest.mark.parametrize("processor", ["jupyter", "mkdocs"])
@pytest.mark.parametrize("extension", ["ipynb", "py", "md"])
def test_notebook_embeds_local_images(
    tmp_path: Path,
    processor: str,
    extension: str,
) -> None:
    # Markdown images and raw HTML images are embedded from the notebook's
    # directory. Literal code and rich HTML outputs must remain untouched.
    notebook = _notebook(saved_output=True)
    notebook["cells"][0]["source"] = [
        '# Pictures\n\n![Markdown](space%20image.png "Caption")\n\n',
        '<img src="diagram.svg" alt="Inline" width="17" data-kind="kept">\n\n',
        '<div><img src="diagram.svg" alt="Block"></div>\n\n',
        "![Missing](missing.png)\n\n![Remote](https://example.test/remote.png)\n\n",
        "![Outside](../outside.png)\n\n",
        '```html\n<img src="space%20image.png" alt="Literal">\n```\n',
    ]
    notebook["cells"][1]["outputs"] = [
        {
            "output_type": "display_data",
            "metadata": {},
            "data": {"text/html": '<img src="diagram.svg" alt="Output">'},
        }
    ]
    config, settings = _site_markdown_project(
        tmp_path, notebook, f"demo.{extension}"
    )
    settings["markdown_extensions"].append("fenced_code")
    # Missing and out-of-tree images are deliberately retained as URLs.
    settings["validation"] = {"links": {"not_found": "ignore"}}
    png = b"local PNG bytes"
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"/>'
    (tmp_path / "docs/space image.png").write_bytes(png)
    (tmp_path / "docs/diagram.svg").write_bytes(svg)
    (tmp_path / "outside.png").write_bytes(b"outside the notebook directory")
    settings["plugins"]["mkdocs-jupyter"].update(
        markdown_cell_processor=processor,
        html_exporter_options={"embed_images": True},
    )
    config.write_text(safe_dump(settings), encoding="utf-8")

    zensical.build(str(config), {"clean": True, "strict": True})

    html = (tmp_path / "site/demo/index.html").read_text("utf-8")
    page = BeautifulSoup(html, "html.parser")
    markdown = page.select_one("img[alt=Markdown]")
    assert _string_attribute(markdown, "src") == (
        "data:image/png;base64," + b64encode(png).decode()
    )
    assert _string_attribute(markdown, "title") == "Caption"
    inline = page.select_one("img[alt=Inline]")
    assert _string_attribute(inline, "src") == (
        "data:image/svg+xml;base64," + b64encode(svg).decode()
    )
    assert _string_attribute(inline, "width") == "17"
    assert _string_attribute(inline, "data-kind") == "kept"
    block = page.select_one("img[alt=Block]")
    assert _string_attribute(block, "src") == _string_attribute(inline, "src")
    missing = page.select_one("img[alt=Missing]")
    assert _string_attribute(missing, "src") == "../missing.png"
    remote = page.select_one("img[alt=Remote]")
    assert _string_attribute(remote, "src") == "https://example.test/remote.png"
    outside = page.select_one("img[alt=Outside]")
    assert not _string_attribute(outside, "src").startswith("data:")
    assert page.select_one("img[alt=Literal]") is None
    code = page.select_one(".jp-MarkdownCell pre")
    assert code is not None
    assert 'src="space%20image.png"' in code.get_text()
    if extension == "ipynb":
        output = page.select_one("img[alt=Output]")
        assert _string_attribute(output, "src") == "../diagram.svg"


@pytest.mark.parametrize("processor", ["jupyter", "mkdocs"])
def test_image_bytes_invalidate_executed_notebook_cache(
    tmp_path: Path,
    processor: str,
) -> None:
    # A counter makes execution observable: unchanged images reuse conversion,
    # while changed, removed, and newly present images require reconversion.
    notebook = _notebook(saved_output=False)
    notebook["cells"][0]["source"] = ["# Pictures\n\n![Image](picture.png)\n"]
    notebook["cells"][1]["source"] = [
        (
            "from pathlib import Path\n"
            "counter = Path('counter.txt')\n"
            "count = int(counter.read_text()) if counter.exists() else 0\n"
            "counter.write_text(str(count + 1))\nprint(count + 1)"
        )
    ]
    config, settings = _site_markdown_project(tmp_path, notebook)
    image = tmp_path / "docs/picture.png"
    image.write_bytes(b"FIRST")
    original_times = image.stat()
    counter = tmp_path / "docs/counter.txt"
    settings["plugins"]["mkdocs-jupyter"].update(
        execute=True,
        allow_errors=False,
        markdown_cell_processor=processor,
        html_exporter_options={"embed_images": True},
    )
    config.write_text(safe_dump(settings), encoding="utf-8")

    zensical.build(str(config), {"clean": True, "strict": True})
    zensical.build(str(config), {"clean": False, "strict": True})

    assert counter.read_text() == "1"

    image.write_bytes(b"SECOND")
    os.utime(image, (original_times.st_atime, original_times.st_mtime))
    zensical.build(str(config), {"clean": False, "strict": True})

    assert counter.read_text() == "2"
    html = (tmp_path / "site/demo/index.html").read_text("utf-8")
    assert "data:image/png;base64," + b64encode(b"SECOND").decode() in html

    image.unlink()
    zensical.build(str(config), {"clean": False, "strict": True})

    assert counter.read_text() == "3"

    image.write_bytes(b"THIRD")
    zensical.build(str(config), {"clean": False, "strict": True})

    assert counter.read_text() == "4"
    html = (tmp_path / "site/demo/index.html").read_text("utf-8")
    assert "data:image/png;base64," + b64encode(b"THIRD").decode() in html


@pytest.mark.parametrize("exclude_anchors", [False, True])
def test_notebook_exporter_heading_options(
    tmp_path: Path,
    exclude_anchors: bool,
) -> None:
    source = tmp_path / "demo.ipynb"
    _write_notebook(source, _notebook(saved_output=True))
    options = _normalize_jupyter({"cache_dir": str(tmp_path / "cache")})
    jupyter.render(str(source), json.dumps(options))
    options["html_exporter_options"] = {
        "anchor_link_text": "Link",
        "exclude_anchor_links": exclude_anchors,
        "exclude_input": True,
        "exclude_output": True,
    }

    rendered = jupyter.render(str(source), json.dumps(options))

    page = BeautifulSoup(rendered["content"], "html.parser")
    anchors = page.select(".headerlink")
    assert [anchor.get_text() for anchor in anchors] == (
        [] if exclude_anchors else ["Link", "Link"]
    )
    assert page.select_one(".jp-CodeCell .jp-InputArea") is not None
    assert page.select_one(".jp-OutputArea-output") is None
    assert rendered["title"] == "Notebook title"
    assert rendered["toc"][0]["children"][0]["id"] == "section"


def test_notebook_exporter_preserves_plugin_settings(tmp_path: Path) -> None:
    source = tmp_path / "demo.ipynb"
    _write_notebook(source, _notebook(saved_output=True))
    options = _normalize_jupyter(
        {
            "cache": False,
            "show_input": False,
            "no_prompt": True,
            "include_requirejs": True,
            "html_exporter_options": {
                "exclude_input": False,
                "exclude_input_prompt": False,
                "exclude_output_prompt": False,
                "require_js_url": "/require.js",
            },
        }
    )

    rendered = jupyter.render(str(source), json.dumps(options))

    page = BeautifulSoup(rendered["content"], "html.parser")
    inputs = page.select(
        ".jp-CodeCell .jp-InputArea, .jp-InputPrompt, .jp-OutputPrompt"
    )
    assert inputs == []
    assert page.select_one(".jp-OutputArea-output") is not None
    assert page.select_one('script[src="/require.js"]') is not None


@pytest.mark.parametrize("processor", ["jupyter", "mkdocs"])
def test_notebook_exporter_sanitizes_html(
    tmp_path: Path, processor: str
) -> None:
    notebook = _notebook(saved_output=True)
    notebook["cells"][0]["source"] = [
        '# Safe\n\n## <span onclick="unsafe()">Heading</span>\n\n',
        "<script>markdown()</script>",
    ]
    notebook["cells"][1]["outputs"] = [
        {
            "output_type": "display_data",
            "metadata": {},
            "data": {
                "text/html": "<script>output()</script><p>Safe output</p>"
            },
        }
    ]
    notebook["cells"][1]["metadata"]["tags"] = [
        '<script id="tag">tag()</script>'
    ]
    config, settings = _site_markdown_project(tmp_path, notebook)
    settings["plugins"]["mkdocs-jupyter"].update(
        markdown_cell_processor=processor,
        include_requirejs=True,
        html_exporter_options={"sanitize_html": True},
    )
    config.write_text(safe_dump(settings), encoding="utf-8")

    # The sanitized conversion must remain safe on both a miss and a cache hit.
    for clean in (True, False):
        zensical.build(str(config), {"clean": clean, "strict": True})

        html = (tmp_path / "site/demo/index.html").read_text("utf-8")
        page = BeautifulSoup(html, "html.parser")
        assert page.select_one(".jp-MarkdownCell script") is None
        assert page.select_one(".jp-OutputArea-output script") is None
        assert page.select_one("script#tag") is None
        assert page.select_one("[onclick]") is None
        assert "Safe output" in page.get_text()
        assert page.select_one('script[src*="require"]') is not None
        wrapper = page.select_one(".jupyter-wrapper")
        assert _string_attribute(wrapper, "data-jupyter-dark-scheme") == "slate"


def test_site_markdown_sanitization_rejects_wrapper_breakouts(
    tmp_path: Path,
) -> None:
    notebook = _notebook(saved_output=True)
    forged = b64encode(b'<script id="forged">unsafe()</script>').decode()
    notebook["cells"][0]["source"] = [
        "# Title\n\n</div></div></div></div>\n\n",
        '<script id="breakout">unsafe()</script>\n\n',
        f"<!--zensical:notebook-html:{forged}-->\n\n",
        f"<!--zensical:notebook-html:{'0' * 32}:{forged}-->\n\n",
        '<a href="javascript:unsafe()" onclick="unsafe()">Link</a>',
    ]
    config, settings = _site_markdown_project(tmp_path, notebook)
    plugin = settings["plugins"]["mkdocs-jupyter"]
    plugin["html_exporter_options"] = {"sanitize_html": True}
    config.write_text(safe_dump(settings), encoding="utf-8")

    zensical.build(str(config), {"clean": True, "strict": True})

    html = (tmp_path / "site/demo/index.html").read_text("utf-8")
    page = BeautifulSoup(html, "html.parser")
    assert page.select_one("script#breakout, script#forged, [onclick]") is None
    assert page.select_one('a[href^="javascript:"]') is None
    assert page.select_one(".jp-CodeCell pre") is not None


@pytest.mark.parametrize("directory_urls", [True, False])
@pytest.mark.parametrize("processor", ["jupyter", "mkdocs"])
@pytest.mark.parametrize(
    "filename",
    ["demo.ipynb", "index.ipynb", "README.ipynb", "café 100%.ipynb"],
)
def test_notebook_links_follow_admitted_page_routes(
    tmp_path: Path, directory_urls: bool, filename: str, processor: str
) -> None:
    # Links are exchanged between Markdown, notebooks, and downloadable files.
    docs = tmp_path / "docs"
    guide = docs / "guide"
    guide.mkdir(parents=True)
    (docs / "index.md").write_text(
        f"# Home\n\n[Notebook](<guide/{filename}>)\n", encoding="utf-8"
    )
    (docs / "other.ipynb").write_text(
        json.dumps(_notebook(saved_output=True)), encoding="utf-8"
    )
    (guide / "image.png").write_bytes(b"image")
    (guide / "script.py").write_text("print('download')\n", encoding="utf-8")
    (guide / "skip.ipynb").write_text("downloadable notebook", encoding="utf-8")
    notebook = _notebook(saved_output=False)
    notebook["cells"][0]["source"] = [
        (
            "# Links\n\n[Home](../index.md?view=full#home)\n\n"
            "[Other](../other.ipynb#notebook-title)\n\n"
            '<a href="../other.ipynb">Raw</a>\n\n'
            "[Script](script.py)\n\n[Ignored](skip.ipynb)\n\n"
            "![Image](image.png)\n\n[Local](#links)\n\n"
            "[External](https://example.org/)\n\n[Root](/global.png)\n"
        )
    ]
    notebook["cells"][1]["outputs"] = [
        {
            "output_type": "display_data",
            "metadata": {},
            "data": {
                "text/html": (
                    '<a href="../other.ipynb#notebook-title">Output link</a>'
                    '<img src="image.png" alt="Output image">'
                )
            },
        }
    ]
    (guide / filename).write_text(json.dumps(notebook), encoding="utf-8")
    config = tmp_path / "mkdocs.yml"
    config.write_text(
        f"site_name: Links\nuse_directory_urls: {str(directory_urls).lower()}\n"
        "plugins:\n  - mkdocs-jupyter:\n      cache: false\n"
        f"      markdown_cell_processor: {processor}\n"
        '      include: ["*.ipynb"]\n      ignore: ["skip.ipynb"]\n',
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": True, "strict": True})

    stem = filename.removesuffix(".ipynb")
    if stem == "README":
        stem = "index"
    if stem != "index" and directory_urls:
        route = f"guide/{stem}/"
        destination = f"guide/{stem}/index.html"
    else:
        destination = f"guide/{stem}.html"
        route = "guide/" if directory_urls else destination
    base = f"https://example.test/{quote(route)}"
    page_html = (tmp_path / "site" / destination).read_text("utf-8")
    page = BeautifulSoup(page_html, "html.parser")
    content = page.select_one(".md-content")
    assert content is not None
    links = {
        link.get_text(): _string_attribute(link, "href")
        for link in content.select("a[href]")
    }
    home = "" if directory_urls else "index.html"
    other = "other/" if directory_urls else "other.html"
    absolute_links = {
        label: urljoin(base, href) for label, href in links.items()
    }
    expected_home = f"https://example.test/{home}?view=full#home"
    expected_other = f"https://example.test/{other}#notebook-title"

    # Page targets are routed, while assets and non-relative URLs are retained.
    assert absolute_links["Home"] == expected_home
    assert absolute_links["Other"] == expected_other
    assert absolute_links["Raw"] == f"https://example.test/{other}"
    assert absolute_links["Output link"] == expected_other
    assert absolute_links["Script"] == "https://example.test/guide/script.py"
    assert absolute_links["Ignored"] == "https://example.test/guide/skip.ipynb"
    image = content.select_one("img[alt=Image]")
    image_url = _string_attribute(image, "src")
    assert urljoin(base, image_url) == "https://example.test/guide/image.png"
    image = content.select_one('img[alt="Output image"]')
    image_url = _string_attribute(image, "src")
    assert urljoin(base, image_url) == "https://example.test/guide/image.png"
    assert links["Local"] == "#links"
    assert links["External"] == "https://example.org/"
    assert links["Root"] == "/global.png"

    home_html = (tmp_path / "site/index.html").read_text("utf-8")
    home_page = BeautifulSoup(home_html, "html.parser")
    incoming = {
        link.get_text(): _string_attribute(link, "href")
        for link in home_page.select(".md-content a[href]")
    }
    assert urljoin("https://example.test/", incoming["Notebook"]) == base
    assert (tmp_path / "site/guide/script.py").is_file()
    assert (tmp_path / "site/guide/skip.ipynb").is_file()


@pytest.mark.parametrize("toc_depth", [2, 6])
def test_notebook_toc_matches_rendered_headings(
    tmp_path: Path, toc_depth: int
) -> None:
    # IDs for formatted and repeated headings are shared across cells.
    notebook = _notebook(saved_output=False)
    notebook["cells"] = [
        {
            "cell_type": "markdown",
            "id": "first",
            "metadata": {},
            "source": [
                "# Using `foo`\n\n## Same\n\n### Deep\n\n",
                "```python\n# Not a heading\n```\n",
            ],
        },
        {
            "cell_type": "markdown",
            "id": "second",
            "metadata": {},
            "source": ["## Same\n\n## AT&amp;T\n\n## Café\n\nSetext\n------\n"],
        },
    ]
    source = tmp_path / "demo.ipynb"
    source.write_text(json.dumps(notebook), encoding="utf-8")
    settings = _normalize_jupyter({"cache": False, "toc_depth": toc_depth})

    rendered = jupyter.render(str(source), json.dumps(settings))

    page = BeautifulSoup(rendered["content"], "html.parser")
    headings = page.select("h1,h2,h3")
    assert [heading["id"] for heading in headings] == [
        "using-foo",
        "same",
        "deep",
        "same_1",
        "att",
        "cafe",
        "setext",
    ]
    assert rendered["title"] == "Using foo"

    def sections(items: list[dict]) -> list[dict]:
        result = []
        for item in items:
            result.append(item)
            result.extend(sections(item["children"]))
        return result

    toc = sections(rendered["toc"])
    visible_ids = [
        heading["id"]
        for heading in headings
        if int(heading.name[1]) <= toc_depth
    ]
    assert [section["id"] for section in toc] == visible_ids
    assert toc[0]["title"] == "Using foo"
    assert "<code>foo</code>" in toc[0]["content"]
    for heading in headings:
        anchor = heading.select_one("a.anchor-link")
        assert _string_attribute(anchor, "href") == f"#{heading['id']}"


@pytest.mark.parametrize("version", [2, 3, 4])
@pytest.mark.parametrize("custom_url", ["", "/assets/mathjax.js?x=1&y=2"])
def test_notebook_loads_mathjax(
    tmp_path: Path, custom_url: str, version: int
) -> None:
    # Each major version must be loaded from its default or configured URL.
    source = tmp_path / "demo.ipynb"
    source.write_text(
        json.dumps(_notebook(saved_output=True)), encoding="utf-8"
    )
    settings = _normalize_jupyter(
        {
            "cache": False,
            "mathjax_version": version,
            "custom_mathjax_url": custom_url,
        }
    )

    rendered = jupyter.render(str(source), json.dumps(settings))

    page = BeautifulSoup(rendered["content"], "html.parser")
    if version == 2:
        script = page.select_one("script[src]")
        url = _string_attribute(script, "src")
        assert url == custom_url if custom_url else "2.7.7" in url
        assert "MathJax.Hub.Config" in rendered["content"]
    else:
        script = page.select_one("script[data-zensical-mathjax]")
        url = _string_attribute(script, "data-mathjax-url")
        expected = "3.2.2/es5/" if version == 3 else "4.1.3/"
        assert url == custom_url if custom_url else expected in url
        assert "MathJax.Hub.Config" not in rendered["content"]


@pytest.mark.parametrize("version", [2, 3, 4])
def test_notebook_math_regions(tmp_path: Path, version: int) -> None:
    # Inline math, display math, AMS environments, and LaTeX outputs must be
    # recognized even when a site's MathJax runtime ignores ordinary HTML.
    notebook = _notebook(saved_output=False)
    notebook["cells"][0]["source"] = [
        "# Math\n\nInline $x < y$.\n\n$$x^2$$\n\n",
        r"\begin{align}x &= y\label{eq:x}\end{align}",
        "\n\n`$literal$`\n",
    ]
    notebook["cells"][1]["outputs"] = [
        {
            "output_type": "display_data",
            "metadata": {},
            "data": {"text/latex": r"$\frac{a}{b} < 1$"},
        }
    ]
    source = tmp_path / "demo.ipynb"
    _write_notebook(source, notebook)
    settings = _normalize_jupyter({"cache": False, "mathjax_version": version})

    rendered = jupyter.render(str(source), json.dumps(settings))

    page = BeautifulSoup(rendered["content"], "html.parser")
    regions = page.select(".arithmatex")
    if version == 2:
        assert regions == []
        assert "$x < y$" in page.get_text()
    else:
        assert [region.get_text() for region in regions] == [
            r"\(x < y\)",
            r"\[x^2\]",
            r"\begin{align}x &= y\label{eq:x}\end{align}",
            r"\(\frac{a}{b} < 1\)",
        ]
    assert "&lt;" in rendered["content"]
    code = page.select_one(".jp-MarkdownCell code")
    assert code is not None
    assert code.get_text() == "$literal$"


def test_mathjax_changes_invalidate_notebook_cache(tmp_path: Path) -> None:
    # Unchanged notebook bytes must not conceal a changed MathJax setting.
    source = tmp_path / "demo.ipynb"
    _write_notebook(source, _notebook(saved_output=False))
    settings = _normalize_jupyter({"cache_dir": str(tmp_path / "cache")})
    initial = jupyter.render(str(source), json.dumps(settings))["content"]

    settings["mathjax_version"] = 3
    changed = jupyter.render(str(source), json.dumps(settings))["content"]

    settings["custom_mathjax_url"] = "/local/tex-chtml.js"
    custom = jupyter.render(str(source), json.dumps(settings))["content"]

    assert "mathjax@4.1.3/" in initial
    assert "mathjax@3.2.2/es5/" in changed
    assert "/local/tex-chtml.js" in custom


def test_notebook_mathjax_runtime(tmp_path: Path) -> None:
    # Startup, site-owned runtimes, and navigation are exercised in JavaScript.
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required to exercise the MathJax loader")
    source = tmp_path / "demo.ipynb"
    _write_notebook(source, _notebook(saved_output=False))
    settings = _normalize_jupyter({"cache": False})
    rendered = jupyter.render(str(source), json.dumps(settings))
    page = BeautifulSoup(rendered["content"], "html.parser")
    script = page.select_one("script[data-zensical-mathjax]")
    assert script is not None
    harness = Path(__file__).with_name("notebook_mathjax.cjs")

    subprocess.run(  # noqa: S603
        [node, harness],
        input=script.get_text(),
        text=True,
        check=True,
        capture_output=True,
    )


def test_site_markdown_math_uses_site_configuration(tmp_path: Path) -> None:
    # Markdown math is handled by the site extension. LaTeX outputs must use
    # compatible regions without introducing another MathJax loader.
    notebook = _notebook(saved_output=False)
    notebook["cells"][0]["source"] = ["# Math\n\nInline $x$.\n\n$$y$$\n"]
    notebook["cells"][1]["outputs"] = [
        {
            "output_type": "display_data",
            "metadata": {},
            "data": {"text/latex": r"$$\frac{a}{b}$$"},
        }
    ]
    config, settings = _site_markdown_project(tmp_path, notebook)
    settings["markdown_extensions"].append(
        {
            "pymdownx.arithmatex": {"generic": True},
        }
    )
    config.write_text(safe_dump(settings), encoding="utf-8")

    zensical.build(str(config), {"clean": True, "strict": True})

    html = (tmp_path / "site/demo/index.html").read_text("utf-8")
    page = BeautifulSoup(html, "html.parser")
    assert [region.get_text() for region in page.select(".arithmatex")] == [
        r"\(x\)",
        r"\[y\]",
        r"\[\frac{a}{b}\]",
    ]
    assert page.select_one("script[data-zensical-mathjax]") is None
    assert "MathJax.Hub.Config" not in html


def test_identical_notebooks_execute_with_their_own_data(
    tmp_path: Path,
) -> None:
    # Different data is read by identical sources in their own directories.
    notebook = _notebook(saved_output=False)
    notebook["cells"][1]["source"] = [
        "from pathlib import Path\nprint(Path('data.txt').read_text())"
    ]
    settings = _normalize_jupyter(
        {
            "execute": True,
            "allow_errors": False,
            "cache_dir": str(tmp_path / "cache"),
        }
    )
    outputs = []

    for name, value in (("one", "FIRST"), ("two", "SECOND")):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "data.txt").write_text(value, encoding="utf-8")
        source = directory / "demo.ipynb"
        source.write_text(json.dumps(notebook), encoding="utf-8")

        rendered = jupyter.render(str(source), json.dumps(settings))
        page = BeautifulSoup(rendered["content"], "html.parser")
        output = page.select_one(".jp-OutputArea-output")
        assert output is not None
        outputs.append(output.get_text(strip=True))

    assert outputs == ["FIRST", "SECOND"]


@pytest.mark.parametrize("extension", ["py", "md"])
def test_jupytext_execution_reads_data_beside_source(
    tmp_path: Path, extension: str
) -> None:
    # The source directory is retained when an in-memory stream is used.
    source = tmp_path / f"demo.{extension}"
    code = "from pathlib import Path\nprint(Path('data.txt').read_text())"
    if extension == "py":
        source.write_text(f"# %%\n{code}\n", encoding="utf-8")
    else:
        source.write_text(f"```python\n{code}\n```\n", encoding="utf-8")
    (tmp_path / "data.txt").write_text("SOURCE LOCAL", encoding="utf-8")
    settings = _normalize_jupyter(
        {"cache": False, "execute": True, "allow_errors": False}
    )

    rendered = jupyter.render(str(source), json.dumps(settings))

    page = BeautifulSoup(rendered["content"], "html.parser")
    output = page.select_one(".jp-OutputArea-output")
    assert output is not None
    assert output.get_text(strip=True) == "SOURCE LOCAL"


def test_serve_refreshes_notebook_and_evicts_cache(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    notebook = _notebook(saved_output=True)
    source = docs / "demo.ipynb"
    source.write_text(json.dumps(notebook), encoding="utf-8")
    inherited = docs / ".meta.yml"
    inherited.write_text(
        "description: Initial inherited description\n", encoding="utf-8"
    )
    config = tmp_path / "mkdocs.yml"
    config.write_text(
        "site_name: Notebooks\n"
        "dev_addr: 127.0.0.1:0\n"
        "plugins:\n  - meta\n  - mkdocs-jupyter:\n"
        "      cache_dir: .cache/notebooks\n",
        encoding="utf-8",
    )
    log = (tmp_path / "serve.log").open("w+", encoding="utf-8")
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "zensical", "serve", "-f", str(config)],
        cwd=tmp_path,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    page = tmp_path / "site" / "demo" / "index.html"
    cache = tmp_path / ".cache" / "notebooks"

    def wait_for(expected: str, old_cache: Path | None = None) -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if (
                page.is_file()
                and expected in page.read_text(encoding="utf-8")
                and len(list(cache.glob("*.json"))) == 1
                and (old_cache is None or not old_cache.exists())
            ):
                return
            if process.poll() is not None:
                break
            time.sleep(0.02)
        log.flush()
        log.seek(0)
        raise AssertionError(f"serve did not refresh notebook: {log.read()}")

    try:
        wait_for("Notebook title")
        first = next(cache.glob("*.json"))
        notebook["cells"][0]["source"] = ["# Updated notebook title\n"]
        source.write_text(json.dumps(notebook), encoding="utf-8")
        wait_for("Updated notebook title", first)

        # Metadata edits must also invalidate notebook page descriptors.
        inherited.write_text(
            "description: Updated inherited description\n", encoding="utf-8"
        )
        wait_for("Updated inherited description")
        frontmatter = "---\ndescription: Local notebook description\n---\n"
        notebook["cells"][0]["source"].insert(0, frontmatter)
        source.write_text(json.dumps(notebook), encoding="utf-8")
        wait_for("Local notebook description")
        source.unlink()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if not page.exists() and not list(cache.glob("*.json")):
                break
            if process.poll() is not None:
                break
            time.sleep(0.02)
        else:
            raise AssertionError("serve retained a deleted notebook or cache")
        assert not page.exists()
        assert not list(cache.glob("*.json"))
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        log.close()


@pytest.mark.parametrize("include_source", [True, False])
@pytest.mark.parametrize("directory_urls", [True, False])
def test_source_download_url_is_available_only_when_published(
    tmp_path: Path, include_source: bool, directory_urls: bool
) -> None:
    # Reserved characters and the already encoded site prefix are retained.
    docs = tmp_path / "docs"
    docs.mkdir()
    name = "café #?100%.ipynb"
    _write_notebook(docs / name, _notebook(saved_output=True))
    overrides = tmp_path / "overrides"
    overrides.mkdir()
    (overrides / "main.html").write_text(
        "{% set url = page.nb_url if page.nb_url is defined else none %}"
        '{{ {"nb_url": url} | tojson }}',
        encoding="utf-8",
    )
    config = tmp_path / "mkdocs.yml"
    config.write_text(
        safe_dump(
            {
                "site_name": "Downloads",
                "site_url": "https://example.com/docs%20guide/",
                "use_directory_urls": directory_urls,
                "theme": {"name": "material", "custom_dir": "overrides"},
                "plugins": {
                    "mkdocs-jupyter": {"include_source": include_source}
                },
            }
        ),
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": True, "strict": True})

    destination = tmp_path / "site"
    if directory_urls:
        destination /= Path(name).stem
        page_path = destination / "index.html"
    else:
        page_path = destination / Path(name).with_suffix(".html")
    page = json.loads(page_path.read_text("utf-8"))
    if include_source:
        relative = f"{Path(name).stem}/{name}" if directory_urls else name
        assert page["nb_url"] == f"/docs%20guide/{quote(relative)}"
        assert (destination / name).read_bytes() == (docs / name).read_bytes()
    else:
        assert page["nb_url"] is None
        assert not (destination / name).exists()


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize("directory_urls", [True, False])
def test_relative_mathjax_url_is_rebased_for_notebook_route(
    tmp_path: Path, version: int, directory_urls: bool
) -> None:
    docs = tmp_path / "docs"
    guide = docs / "guide"
    guide.mkdir(parents=True)
    _write_notebook(guide / "demo.ipynb", _notebook(saved_output=True))
    config = tmp_path / "mkdocs.yml"
    config.write_text(
        safe_dump(
            {
                "site_name": "Local MathJax",
                "use_directory_urls": directory_urls,
                "plugins": {
                    "mkdocs-jupyter": {
                        "mathjax_version": version,
                        "custom_mathjax_url": "../assets/mathjax.js?x=1&y=2",
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": True, "strict": True})

    relative_page = (
        "guide/demo/index.html" if directory_urls else "guide/demo.html"
    )
    html = (tmp_path / "site" / relative_page).read_text("utf-8")
    page = BeautifulSoup(html, "html.parser")
    loader = page.select_one("script[data-zensical-mathjax]")
    loader_url = _string_attribute(loader, "data-mathjax-url")
    resolved = urljoin(f"https://example.com/{relative_page}", loader_url)
    assert resolved == "https://example.com/assets/mathjax.js?x=1&y=2"


@pytest.mark.parametrize("tags", ["hide", None, 1, [1], {"hide": True}])
def test_tag_removal_requires_lists_of_strings(tags: object) -> None:
    message = "remove_input_tags must be a list of strings"
    with pytest.raises(ConfigurationError, match=message):
        _normalize_jupyter({"remove_tag_config": {"remove_input_tags": tags}})


def test_tag_removal_rejects_unknown_options() -> None:
    options = {"remove_tag_config": {"remove_imput_tags": ["hide"]}}

    with pytest.raises(ConfigurationError, match="remove_imput_tags"):
        _normalize_jupyter(options)


def test_empty_tag_removal_lists_leave_cells_visible(tmp_path: Path) -> None:
    source = tmp_path / "demo.ipynb"
    _write_notebook(source, _notebook(saved_output=True))
    options = _normalize_jupyter(
        {
            "cache": False,
            "remove_tag_config": {
                "remove_cell_tags": [],
                "remove_all_outputs_tags": [],
                "remove_single_output_tags": [],
                "remove_input_tags": [],
            },
        }
    )

    rendered = jupyter.render(str(source), json.dumps(options))

    page = BeautifulSoup(rendered["content"], "html.parser")
    assert page.select_one(".jp-MarkdownCell") is not None
    assert page.select_one(".jp-CodeCell .jp-InputArea") is not None
    assert page.select_one(".jp-OutputArea-output") is not None


@pytest.mark.parametrize("processor", ["jupyter", "mkdocs"])
@pytest.mark.parametrize("sanitize", [False, True])
def test_notebook_widgets_initialize_after_instant_navigation(
    tmp_path: Path, processor: str, sanitize: bool
) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required to exercise the widget runtime")
    notebook = _notebook(saved_output=True)
    notebook["metadata"]["widgets"] = {
        "application/vnd.jupyter.widget-state+json": {
            "version_major": 2,
            "version_minor": 0,
            "state": {
                "slider": {
                    "model_name": "IntSliderModel",
                    "model_module": "@jupyter-widgets/controls",
                    "model_module_version": "2.0.0",
                    "state": {"value": 5},
                }
            },
        },
    }
    notebook["cells"][1]["outputs"] = [
        {
            "output_type": "display_data",
            "metadata": {},
            "data": {
                "application/vnd.jupyter.widget-view+json": {
                    "version_major": 2,
                    "version_minor": 0,
                    "model_id": "slider",
                }
            },
        }
    ]
    config, settings = _site_markdown_project(tmp_path, notebook)
    settings["plugins"]["mkdocs-jupyter"].update(
        markdown_cell_processor=processor,
        html_exporter_options={"sanitize_html": sanitize},
    )
    config.write_text(safe_dump(settings), encoding="utf-8")
    zensical.build(str(config), {"clean": True, "strict": True})
    html = (tmp_path / "site/demo/index.html").read_text("utf-8")
    page = BeautifulSoup(html, "html.parser")
    loader = page.select_one("script[data-zensical-widgets]")
    assert loader is not None
    state = page.select_one('script[type$="widget-state+json"]')
    view = page.select_one('script[type$="widget-view+json"]')
    assert state is not None
    assert view is not None
    assert json.loads(view.get_text())["model_id"] == "slider"
    assert "slider" in json.loads(state.get_text())["state"]

    subprocess.run(  # noqa: S603
        [node, str(Path(__file__).with_name("notebook_widgets.cjs"))],
        input=loader.get_text(),
        text=True,
        check=True,
        capture_output=True,
    )


@pytest.mark.parametrize("ignore_h1", [False, True])
@pytest.mark.parametrize("navigation", [False, True])
def test_site_markdown_notebook_exposes_page_title_context(
    tmp_path: Path, ignore_h1: bool, navigation: bool
) -> None:
    # Source titles are exposed during body expansion. Rendered titles are
    # supplied to templates afterward, as for ordinary Markdown pages.
    notebook = _notebook(saved_output=True)
    notebook["cells"][0]["source"] = [
        "---\ntitle: Metadata {{ label }}\n---\n\n",
        "# Notebook heading\n\nPage context: {{ page.title }}\n",
    ]
    config, settings = _site_markdown_project(tmp_path, notebook)
    settings["plugins"]["macros"] = {}
    settings["plugins"]["mkdocs-jupyter"]["ignore_h1_titles"] = ignore_h1
    settings["extra"] = {"label": "rendered"}
    if navigation:
        settings["nav"] = [{"Navigation {{ label }}": "demo.ipynb"}]
    config.write_text(safe_dump(settings), encoding="utf-8")

    zensical.build(str(config), {"clean": True, "strict": True})

    page = BeautifulSoup(
        (tmp_path / "site/demo/index.html").read_text("utf-8"), "html.parser"
    )
    assert page.title is not None
    assert page.title.get_text() == "Metadata rendered - Notebook Markdown"
    cell = page.select_one(".jp-MarkdownCell")
    assert cell is not None
    source_title = (
        "Navigation {{ label }}" if navigation else "Metadata {{ label }}"
    )
    assert f"Page context: {source_title}" in cell.get_text(" ", strip=True)
    if navigation:
        assert "Navigation rendered" in [
            link.get_text(" ", strip=True)
            for link in page.select("a.md-nav__link")
        ]
