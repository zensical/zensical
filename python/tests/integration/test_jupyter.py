# Copyright (c) 2025-2026 Zensical and contributors
# SPDX-License-Identifier: MIT

"""Notebook pages rendered through Zensical's nbconvert pipeline."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from base64 import b64encode
from typing import TYPE_CHECKING
from unittest.mock import patch
from urllib.parse import quote, urljoin

import pytest
from bs4 import BeautifulSoup

import zensical
from zensical.compat import jupyter
from zensical.config import _normalize_jupyter

if TYPE_CHECKING:
    from pathlib import Path

pytest.importorskip("nbconvert")
pytest.importorskip("jupytext")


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
    assert 'data-clipboard-target="#cell-1"' in content
    assert "Notebook title" in content
    # Explicit navigation labels keep the same precedence as other pages.
    assert "<title>Notebook - Notebooks</title>" in content
    assert 'href="#section"' in content
    assert ">2<" in content
    assert not (site / "demo.ipynb").exists()
    assert not (site / "demo" / "demo.ipynb").exists()
    for variant in ("modern", "classic"):
        styles = site / "assets/stylesheets" / variant
        stylesheet = next(styles.glob("main.*.css"))
        assert ".jupyter-wrapper" in stylesheet.read_text(encoding="utf-8")


@pytest.mark.parametrize("cache", [False, True])
def test_notebook_images_use_cell_attachments(
    tmp_path: Path, cache: bool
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
        notebook["cells"].append({
            "cell_type": "markdown",
            "id": f"image-{index}",
            "metadata": {},
            "source": [
                "# Pictures\n\n",
                f'![Image {index}](attachment:picture "Caption")\n',
            ],
            "attachments": {"picture": {mime_type: data}},
        })

    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("# Home\n", encoding="utf-8")
    source = docs / "demo.ipynb"
    source.write_text(json.dumps(notebook), encoding="utf-8")
    options = (
        f":\n      cache: {str(cache).lower()}\n"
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
        "Image 0", "Image 1", "Image 2"
    ]
    assert [image["title"] for image in images] == ["Caption"] * 3
    headings = page.select(".jupyter-wrapper h1")
    assert [heading["id"] for heading in headings] == [
        "pictures", "pictures_1", "pictures_2"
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
    assert page.select_one("img")["src"] == f"data:image/gif;base64,{gif}"

    # That attachment must not be resolved in a cell with no attachments.
    notebook["cells"].append({
        "cell_type": "markdown",
        "id": "without-attachment",
        "metadata": {},
        "source": ["![Missing](attachment:picture)\n"],
    })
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
    assert home.find("a", string="Python")["href"] == "script/"
    assert home.find("a", string="Markdown")["href"] == "text/"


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


def test_execute_refreshes_missing_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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
        ":\n      execute: true\n      allow_errors: false\n      cache: false",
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


@pytest.mark.parametrize("directory_urls", [True, False])
@pytest.mark.parametrize(
    "filename",
    ["demo.ipynb", "index.ipynb", "README.ipynb", "café 100%.ipynb"],
)
def test_notebook_links_follow_admitted_page_routes(
    tmp_path: Path, directory_urls: bool, filename: str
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
    (guide / "skip.ipynb").write_text(
        "downloadable notebook", encoding="utf-8"
    )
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
    (guide / filename).write_text(json.dumps(notebook), encoding="utf-8")
    config = tmp_path / "mkdocs.yml"
    config.write_text(
        f"site_name: Links\nuse_directory_urls: {str(directory_urls).lower()}\n"
        "plugins:\n  - mkdocs-jupyter:\n      cache: false\n"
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
    links = {
        link.get_text(): link["href"] for link in content.select("a[href]")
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
    assert absolute_links["Script"] == "https://example.test/guide/script.py"
    assert absolute_links["Ignored"] == "https://example.test/guide/skip.ipynb"
    image = content.select_one("img[alt=Image]")
    assert urljoin(base, image["src"]) == "https://example.test/guide/image.png"
    assert links["Local"] == "#links"
    assert links["External"] == "https://example.org/"
    assert links["Root"] == "/global.png"

    home_html = (tmp_path / "site/index.html").read_text("utf-8")
    home_page = BeautifulSoup(home_html, "html.parser")
    incoming = home_page.find("a", string="Notebook")
    assert urljoin("https://example.test/", incoming["href"]) == base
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
        "using-foo", "same", "deep", "same_1", "att", "cafe", "setext"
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
        heading["id"] for heading in headings
        if int(heading.name[1]) <= toc_depth
    ]
    assert [section["id"] for section in toc] == visible_ids
    assert toc[0]["title"] == "Using foo"
    assert "<code>foo</code>" in toc[0]["content"]
    for heading in headings:
        anchor = heading.select_one("a.anchor-link")
        assert anchor["href"] == f"#{heading['id']}"


@pytest.mark.parametrize("custom_url", ["", "https://example.test/mathjax.js"])
def test_notebook_loads_mathjax(tmp_path: Path, custom_url: str) -> None:
    # An empty custom URL must retain nbconvert's default MathJax loader.
    source = tmp_path / "demo.ipynb"
    source.write_text(
        json.dumps(_notebook(saved_output=True)), encoding="utf-8"
    )
    settings = _normalize_jupyter({
        "cache": False,
        "custom_mathjax_url": custom_url,
    })

    rendered = jupyter.render(str(source), json.dumps(settings))

    page = BeautifulSoup(rendered["content"], "html.parser")
    scripts = [script["src"] for script in page.select("script[src]")]
    assert all(scripts)
    if custom_url:
        assert custom_url in scripts
    else:
        assert any("mathjax" in url.lower() for url in scripts)


def test_identical_notebooks_execute_with_their_own_data(
    tmp_path: Path,
) -> None:
    # Different data is read by identical sources in their own directories.
    notebook = _notebook(saved_output=False)
    notebook["cells"][1]["source"] = [
        "from pathlib import Path\nprint(Path('data.txt').read_text())"
    ]
    settings = _normalize_jupyter({
        "execute": True,
        "allow_errors": False,
        "cache_dir": str(tmp_path / "cache"),
    })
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
    settings = _normalize_jupyter({
        "cache": False, "execute": True, "allow_errors": False
    })

    rendered = jupyter.render(str(source), json.dumps(settings))

    page = BeautifulSoup(rendered["content"], "html.parser")
    output = page.select_one(".jp-OutputArea-output")
    assert output.get_text(strip=True) == "SOURCE LOCAL"


def test_serve_refreshes_notebook_and_evicts_cache(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    notebook = _notebook(saved_output=True)
    source = docs / "demo.ipynb"
    source.write_text(json.dumps(notebook), encoding="utf-8")
    config = tmp_path / "mkdocs.yml"
    config.write_text(
        "site_name: Notebooks\n"
        "dev_addr: 127.0.0.1:0\n"
        "plugins:\n  - mkdocs-jupyter:\n"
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
