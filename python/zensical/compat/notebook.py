# Copyright (c) 2025-2026 Zensical and contributors
# SPDX-License-Identifier: MIT

"""Render notebook sources as fragments for Zensical pages."""

from __future__ import annotations

import io
import json
import re
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.etree.ElementTree import Element

import jupytext
import markdown
import mistune
from defusedxml import ElementTree
from markdown.extensions.toc import TocExtension
from nbconvert.exporters import HTMLExporter, MarkdownExporter
from nbconvert.filters.highlight import _pygments_highlight
from nbconvert.filters.markdown_mistune import IPythonRenderer, MarkdownWithMath
from nbconvert.filters.strings import _convert_header_id, html2text
from nbconvert.nbconvertapp import NbConvertApp
from pygments.formatters import HtmlFormatter

if TYPE_CHECKING:
    from collections.abc import Callable

TEMPLATES = Path(__file__).parent / "notebook_templates" / "notebook"


def _heading_id(html: str, label: str) -> str:
    """Give nbconvert headings the same lowercase anchors as the TOC."""
    try:
        heading = ElementTree.fromstring(html)
    except Exception:  # noqa: BLE001 - Keep malformed user HTML as rendered.
        return html
    name = unicodedata.normalize("NFKD", html2text(heading))
    name = name.encode("ascii", "ignore").decode("ascii")
    name = re.sub(r"[^\w\s-]", "", name).strip().lower()
    target = _convert_header_id(re.sub(r"[-\s]+", "-", name))
    heading.set("id", target)
    anchor = Element("a", {"class": "anchor-link", "href": f"#{target}"})
    try:
        anchor.append(ElementTree.fromstring(label))
    except Exception:  # noqa: BLE001 - Plain text is a valid anchor label.
        anchor.text = label
    heading.append(anchor)
    return ElementTree.tostring(heading).decode("utf-8", "replace")


class _NotebookMarkdown(IPythonRenderer):
    def heading(self, text: str, level: int, **attrs: Any) -> str:
        html = super(IPythonRenderer, self).heading(text, level, **attrs)
        return _heading_id(html, self.anchor_link_text)


def _markdown_html(source: str) -> str:
    return MarkdownWithMath(renderer=_NotebookMarkdown(escape=False)).render(
        source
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
            cssclass=f"highlight-ipynb hl-{lang} {classes}"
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
        "CSSHTMLHeaderPreprocessor": {
            "enabled": True,
            "highlight_class": ".highlight-ipynb",
        },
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
        config["TagRemovePreprocessor"] = {"enabled": True}
        for name in names:
            if name in options["remove_tag_config"]:
                # The upstream plugin applies the first configured tag only.
                config["TagRemovePreprocessor"][name] = {
                    options["remove_tag_config"][name][0]
                }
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
    html = HTMLExporter(
        config=app.config,
        template_name="lab",
        template_file="notebook.html.j2",
        extra_template_paths=[str(TEMPLATES)],
        filters={
            "highlight_code": _highlight(
                language, options["highlight_extra_classes"]
            ),
            "markdown2html": _markdown_html,
            "clean_html": lambda value: (
                value.decode() if isinstance(value, bytes) else str(value)
            ),
        },
        theme=options["theme"],
        mathjax_url=options["custom_mathjax_url"],
    )
    content = _export(
        html,
        source,
        {"zensical": {"include_requirejs": options["include_requirejs"]}},
    )
    if options["highlight_extra_classes"]:
        content = content.replace(
            "jp-OutputArea-output",
            "jp-OutputArea-output " + options["highlight_extra_classes"],
        )

    # The TOC describes saved Markdown cells, even when execution changes HTML.
    toc = MarkdownExporter(
        config=_app(options, False).config,
        template_name="markdown",
        template_file="toc.md.j2",
        extra_template_paths=[str(TEMPLATES)],
    )
    body = _export(toc, source)
    body = re.sub(r"```.*?```", "", body, flags=re.DOTALL)
    body = re.sub(r"`[^`\n]*`", "", body)
    body = re.sub(
        r"`[^`]*`",
        lambda match: (
            match.group()
            if re.search(r"^#{1,6} ", match.group(), re.MULTILINE)
            else ""
        ),
        body,
    )
    parser = markdown.Markdown(
        extensions=[TocExtension(toc_depth=options["toc_depth"])]
    )
    parser.convert(body)
    tokens = parser.toc_tokens
    title = next((item["name"] for item in tokens if item["level"] == 1), None)
    return content, tokens, title
