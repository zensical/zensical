# Copyright (c) 2025-2026 Zensical and contributors
# SPDX-License-Identifier: MIT

"""Notebook pages rendered through Zensical's nbconvert pipeline."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

import zensical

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
    stylesheet = next((site / "assets/stylesheets/modern").glob("main.*.css"))
    assert ".jupyter-wrapper" in stylesheet.read_text(encoding="utf-8")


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
    (docs / "index.md").write_text("# Home\n", encoding="utf-8")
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
