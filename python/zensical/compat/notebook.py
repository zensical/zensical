# Copyright (c) 2025-2026 Zensical and contributors
# SPDX-License-Identifier: MIT

"""Render notebook sources as fragments for Zensical pages."""

from __future__ import annotations

import io
import json
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jupytext
import mistune
from bs4 import BeautifulSoup
from jinja2 import pass_context
from markdown.extensions.toc import nest_toc_tokens, slugify, unique
from nbconvert.exporters import HTMLExporter
from nbconvert.filters.highlight import _pygments_highlight
from nbconvert.filters.markdown_mistune import IPythonRenderer, MarkdownWithMath
from nbconvert.nbconvertapp import NbConvertApp
from pygments.formatters.html import HtmlFormatter

from zensical.compat.jupyter import split_front_matter

if TYPE_CHECKING:
    from collections.abc import Callable

    from jinja2.runtime import Context
    from markdown.extensions.toc import _FlatTocToken

    class _HeadingToken(_FlatTocToken):
        """Describe a flat heading with its rendered inline HTML."""

        html: str


TEMPLATES = Path(__file__).parent / "notebook_templates" / "notebook"


class _NotebookExporter(HTMLExporter):
    """Remove page frontmatter before notebook preprocessing and rendering."""

    def from_notebook_node(
        self, nb: Any, resources: dict | None = None, **kwargs: Any
    ) -> tuple[str, dict]:
        path = (resources or {}).get("zensical", {}).get("source", "notebook")
        for index, cell in enumerate(nb.cells):
            if cell.cell_type == "markdown":
                body, front_matter = split_front_matter(cell.source, path)
                if front_matter is not None:
                    nb = deepcopy(nb)
                    nb.cells[index].source = body
                break
        return super().from_notebook_node(nb, resources=resources, **kwargs)


class _NotebookMarkdown(IPythonRenderer):
    """Render notebook headings and collect matching TOC entries."""

    def __init__(self, toc_depth: int) -> None:
        super().__init__(escape=False)
        self.toc_depth = toc_depth
        self.ids: set[str] = set()
        self.toc_tokens: list[_FlatTocToken] = []

    def heading(self, text: str, level: int, **_attrs: Any) -> str:
        name = BeautifulSoup(text, "html.parser").get_text()
        target = unique(slugify(name, "-"), self.ids)
        if level <= self.toc_depth:
            token: _HeadingToken = {
                "level": level,
                "id": target,
                "name": name,
                "html": text,
            }
            self.toc_tokens.append(token)
        return (
            f'<h{level} id="{target}">{text}'
            f'<a class="anchor-link headerlink" href="#{target}">'
            f"{self.anchor_link_text}</a></h{level}>\n"
        )


def _highlight(kernel_language: str, classes: str) -> Callable[..., str]:
    cell = 0

    def render(
        source: str, language: str | None = None, metadata: Any = None
    ) -> str:
        nonlocal cell
        cell += 1
        lang = language or kernel_language
        formatter = HtmlFormatter(
            cssclass=f"highlight highlight-ipynb hl-{lang} {classes}"
        )
        highlighted = _pygments_highlight(source, formatter, lang, metadata)
        return (
            f'{highlighted}<div id="cell-{cell}" class="clipboard-copy-txt">'
            f"{mistune.escape(source)}</div>\n"
        )

    return render


def _app(options: dict[str, Any], execute: bool) -> NbConvertApp:
    app = NbConvertApp()
    app.load_config_file()
    exclude_input = not options["show_input"] or options["no_input"]
    filters = {"exclude_input": exclude_input}
    if options["no_input"] or options["no_prompt"]:
        filters.update(exclude_input_prompt=True, exclude_output_prompt=True)
    config: dict[str, Any] = {
        "TemplateExporter": filters,
        "ExecutePreprocessor": {
            "enabled": execute,
            "store_widget_state": True,
            "kernel_name": options["kernel_name"],
            "allow_errors": options["allow_errors"],
        },
    }
    if options["remove_tag_config"]:
        names = (
            "remove_cell_tags",
            "remove_all_outputs_tags",
            "remove_single_output_tags",
            "remove_input_tags",
        )
        tag_config: dict[str, Any] = {"enabled": True}
        for name in names:
            if name in options["remove_tag_config"]:
                # The upstream plugin applies the first configured tag only.
                tag_config[name] = {options["remove_tag_config"][name][0]}
        config["TagRemovePreprocessor"] = tag_config
    app.config.update(config)
    return app


def _source(path: Path) -> tuple[Any, str]:
    if path.suffix in (".py", ".md"):
        notebook = jupytext.read(path)
        return io.StringIO(
            jupytext.writes(notebook, fmt="ipynb")
        ), notebook.get("metadata", {}).get("kernelspec", {}).get(
            "language", "python"
        )
    try:
        language = json.loads(path.read_text(encoding="utf-8"))["metadata"][
            "kernelspec"
        ]["language"]
    except KeyError:
        language = "python"
    return path, language


def _export(exporter: Any, source: Any, resources: dict | None = None) -> str:
    if isinstance(source, Path):
        content, _ = exporter.from_filename(str(source), resources=resources)
    else:
        source.seek(0)
        content, _ = exporter.from_file(source, resources=resources)
    return content


def render(
    path: str, options: dict[str, Any], execute: bool
) -> tuple[str, list, str | None]:
    """Return the HTML fragment, TOC tokens, and first H1 title."""
    source, language = _source(Path(path))
    app = _app(options, execute)
    # One renderer is shared across cells so heading IDs remain unique.
    renderer = _NotebookMarkdown(options["toc_depth"])
    markdown_parser = MarkdownWithMath(renderer=renderer)

    @pass_context
    def markdown_html(context: Context, source: str) -> str:
        """Render a cell with its own attachments and shared heading IDs."""
        renderer.attachments = context.get("cell", {}).get("attachments", {})
        return markdown_parser.render(source)

    exporter_options = {}
    if options["custom_mathjax_url"]:
        exporter_options["mathjax_url"] = options["custom_mathjax_url"]
    html = _NotebookExporter(
        config=app.config,
        template_name="lab",
        template_file="notebook.html.j2",
        extra_template_paths=[str(TEMPLATES)],
        filters={
            "highlight_code": _highlight(
                language, options["highlight_extra_classes"]
            ),
            "markdown2html": markdown_html,
            "clean_html": lambda value: (
                value.decode() if isinstance(value, bytes) else str(value)
            ),
        },
        theme=options["theme"],
        **exporter_options,
    )
    content = _export(
        html,
        source,
        {
            "metadata": {"path": str(Path(path).absolute().parent)},
            "zensical": {
                "include_requirejs": options["include_requirejs"],
                "source": path,
            },
        },
    )
    if options["highlight_extra_classes"]:
        content = content.replace(
            "jp-OutputArea-output",
            "jp-OutputArea-output " + options["highlight_extra_classes"],
        )

    tokens = nest_toc_tokens(renderer.toc_tokens)
    title = next((item["name"] for item in tokens if item["level"] == 1), None)
    return content, tokens, title
