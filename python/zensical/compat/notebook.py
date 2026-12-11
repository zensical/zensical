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

"""Render notebook sources as fragments for Zensical pages."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
from base64 import b64decode, b64encode
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit

import jupytext
import mistune
from bs4 import BeautifulSoup
from jinja2 import FileSystemLoader, PrefixLoader, pass_context
from markdown import Extension
from markdown.extensions.toc import nest_toc_tokens, slugify, unique
from markdown.postprocessors import Postprocessor
from markdown.preprocessors import Preprocessor
from markdown.treeprocessors import Treeprocessor
from nbconvert.exporters import HTMLExporter
from nbconvert.filters import clean_html
from nbconvert.filters.highlight import _pygments_highlight
from nbconvert.filters.markdown_mistune import IPythonRenderer, MarkdownWithMath
from nbconvert.nbconvertapp import NbConvertApp
from pygments.formatters.html import HtmlFormatter

from zensical.compat.jupyter import split_front_matter

if TYPE_CHECKING:
    from collections.abc import Callable
    from xml.etree.ElementTree import Element

    from jinja2.loaders import BaseLoader
    from jinja2.runtime import Context
    from markdown import Markdown
    from markdown.extensions.toc import _FlatTocToken

    class _HeadingToken(_FlatTocToken):
        """Describe a flat heading with its rendered inline HTML."""

        html: str


TEMPLATES = Path(__file__).parent / "notebook_templates" / "notebook"
_MATHJAX_URLS = {
    2: "https://cdnjs.cloudflare.com/ajax/libs/mathjax/2.7.7/latest.js?config=TeX-AMS_CHTML-full,Safe",
    3: "https://cdn.jsdelivr.net/npm/mathjax@3.2.2/es5/tex-mml-chtml.js",
    4: "https://cdn.jsdelivr.net/npm/mathjax@4.1.3/tex-mml-chtml.js",
}
_NOTEBOOK_HTML = re.compile(
    r"<!--zensical:notebook-html:([a-f0-9]{32}):([A-Za-z0-9+/=]+)-->"
)
_NOTEBOOK_PLACEHOLDER = re.compile(
    r'<div id="zensical-protected-([a-f0-9]{32})-([0-9]+)"></div>'
)


def _protect_html(content: str, token: str) -> str:
    """Protect nbconvert HTML from site Markdown preprocessors."""
    if not content.strip():
        return ""
    encoded = b64encode(content.encode()).decode("ascii")
    return f"<!--zensical:notebook-html:{token}:{encoded}-->"


class _ImageRenderer(IPythonRenderer):
    """Track local image bytes while retaining nbconvert's embedding rules."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.image_dependencies: dict[str, str | None] = {}

    def _src_to_base64(self, src: str) -> str | None:
        try:
            url = urlsplit(src)
        except ValueError:
            return None
        remote = url.netloc or (url.scheme and not os.path.isabs(src))
        if remote or not url.path:
            return None
        local = src if url.scheme else unquote(url.path)
        path = Path(os.path.abspath(Path(self.path) / local))
        if not path.is_relative_to(Path(self.path).absolute()):
            return None
        try:
            embedded = super()._src_to_base64(local)
        except OSError:
            embedded = None
        self.image_dependencies[str(path)] = (
            hashlib.sha256(b64decode(embedded.split(",", 1)[1])).hexdigest()
            if embedded is not None
            else None
        )
        return embedded


class _NotebookHtml(Preprocessor):
    """Restore nbconvert HTML into Python-Markdown's raw HTML stash."""

    def __init__(self, md: Markdown, extension: _NotebookExtension) -> None:
        super().__init__(md)
        self.extension = extension

    def run(self, lines: list[str]) -> list[str]:
        def stash(match: re.Match[str]) -> str:
            if match[1] != self.extension.html_token:
                return match[0]
            self.extension.protected_html.add(
                len(self.md.htmlStash.rawHtmlBlocks)
            )
            return self.md.htmlStash.store(b64decode(match[2]).decode())

        content = _NOTEBOOK_HTML.sub(
            stash,
            "\n".join(lines),
        )
        return content.split("\n")


class _NotebookSanitizer(Postprocessor):
    """Keep generated fragments outside the site Markdown sanitization pass."""

    def __init__(self, md: Markdown, extension: _NotebookExtension) -> None:
        super().__init__(md)
        self.extension = extension

    def run(self, text: str) -> str:
        extension = self.extension
        # Postprocessors are rerun for TOC labels; masked blocks are skipped.
        if len(extension.fragments) == len(extension.protected_html):
            return text
        for index in extension.protected_html:
            if index not in extension.fragments:
                blocks = self.md.htmlStash.rawHtmlBlocks
                extension.fragments[index] = str(blocks[index])
                blocks[index] = extension.placeholder(index)
        return text


class _NotebookCells(Treeprocessor):
    """Resolve cell attachments and collect the first Markdown H1 title."""

    def __init__(self, md: Markdown, extension: _NotebookExtension) -> None:
        super().__init__(md)
        self.extension = extension

    def run(self, root: Element) -> None:
        renderer = self.extension.renderer
        if renderer.embed_images:
            # Raw Markdown HTML is stashed by Python-Markdown. Nbconvert code
            # and rich outputs must remain outside the image embedding pass.
            blocks = self.md.htmlStash.rawHtmlBlocks
            for index, block in enumerate(blocks):
                if index in self.extension.protected_html:
                    continue
                if isinstance(block, str) and "<img" in block.lower():
                    blocks[index] = renderer._html_embed_images(block)
        for cell in root.iter("div"):
            if "jp-MarkdownCell" not in cell.get("class", "").split():
                continue
            data = cell.attrib.pop("data-zensical-attachments", "")
            attachments = json.loads(b64decode(data)) if data else {}
            renderer.attachments = attachments
            for image in cell.iter("img"):
                source = image.get("src", "")
                if source.startswith("attachment:") or renderer.embed_images:
                    embedded = renderer._embed_image_or_attachment(source)
                    image.set("src", embedded)
            if self.extension.title is None:
                heading = next(cell.iter("h1"), None)
                if heading is not None:
                    heading = deepcopy(heading)
                    for child in list(heading):
                        if "headerlink" in child.get("class", "").split():
                            heading.remove(child)
                    self.md.treeprocessors["unescape"].run(heading)
                    html = self.md.serializer(heading)
                    for processor in self.md.postprocessors:
                        html = processor.run(html)
                    soup = BeautifulSoup(html, "html.parser")
                    for image in soup.select("img"):
                        image.replace_with(str(image.get("alt", "")))
                    self.extension.title = " ".join(soup.get_text().split())


class _NotebookExtension(Extension):
    """Add notebook handling to a single site Markdown conversion."""

    def __init__(
        self, path: str, options: dict[str, Any], html_token: str
    ) -> None:
        super().__init__()
        self.title: str | None = None
        self.protected_html: set[int] = set()
        self.html_token = html_token
        self.fragments: dict[int, str] = {}
        self.sanitize = options.get("sanitize_html", False)
        self.renderer = _ImageRenderer(
            path=str(Path(path).absolute().parent),
            embed_images=options.get("embed_images", False),
        )

    def extendMarkdown(self, md: Markdown) -> None:
        # Macros (35) and whitespace normalization (30) are applied before
        # stash insertion. URLs are resolved later by the native HTML pass.
        md.preprocessors.register(_NotebookHtml(md, self), "notebook_html", 29)
        cells = _NotebookCells(md, self)
        # Images are embedded before TOC postprocessing and link rewriting.
        md.treeprocessors.register(cells, "notebook_cells", 8)
        if self.sanitize:
            # Trusted fragments are masked before raw HTML restoration (30).
            # URLs are resolved after sanitization by the native HTML pass.
            sanitizer = _NotebookSanitizer(md, self)
            md.postprocessors.register(sanitizer, "notebook_sanitizer", 30.5)

    def placeholder(self, index: int) -> str:
        """Return a safe placeholder for a trusted exporter fragment."""
        element_id = f"zensical-protected-{self.html_token}-{index}"
        return f'<div id="{element_id}"></div>'

    def sanitize_content(self, content: str) -> str:
        """Sanitize Markdown and restore trusted exporter fragments."""
        original = BeautifulSoup(content, "html.parser")
        soup = BeautifulSoup(clean_html(content), "html.parser")
        theme_attributes = (
            "data-jupyter-theme",
            "data-jupyter-dark-scheme",
            "data-jupyter-dark-selector",
            "data-jp-theme-light",
            "data-jp-theme-name",
        )
        for selector in (".jupyter-wrapper", ".jp-Notebook"):
            elements = zip(
                original.select(selector), soup.select(selector), strict=False
            )
            for before, after in elements:
                for name in theme_attributes:
                    if name in before.attrs:
                        after.attrs[name] = before.attrs[name]

        # The unpredictable token cannot be forged from source Markdown.
        # Runtime scripts and already-sanitized rich output are restored last.
        def restore(match: re.Match[str]) -> str:
            if match[1] != self.html_token:
                return match[0]
            return self.fragments.get(int(match[2]), match[0])

        return _NOTEBOOK_PLACEHOLDER.sub(restore, str(soup))


def sanitize_toc(sections: list[dict[str, Any]]) -> None:
    """Sanitize heading HTML that is also rendered outside notebook cells."""
    for section in sections:
        section["content"] = clean_html(section["content"])
        sanitize_toc(section["children"])


def render_markdown(
    content: str,
    source: str,
    url: str,
    metadata: str,
    toc_depth: int,
    *,
    path: str,
    exporter_options: dict[str, Any],
    html_token: str,
    page_title: str | None = None,
    navigation_title: str | None = None,
    ignore_h1_titles: bool = False,
) -> dict[str, Any]:
    """Process notebook Markdown with the configured site extensions."""
    from zensical.markdown.render import render as render_site  # noqa: PLC0415

    extension = _NotebookExtension(path, exporter_options, html_token)
    rendered = render_site(
        content,
        source,
        url,
        metadata,
        page_title,
        navigation_title,
        extra_extensions=("md_in_html", extension),
    )

    def limit_depth(sections: list[dict]) -> list[dict]:
        return [
            {**section, "children": limit_depth(section["children"])}
            for section in sections
            if section["level"] <= toc_depth
        ]

    if rendered["title"] is None and not ignore_h1_titles:
        rendered["title"] = extension.title
    rendered["toc"] = limit_depth(rendered["toc"])
    rendered["image_dependencies"] = extension.renderer.image_dependencies
    if extension.sanitize:
        rendered["content"] = extension.sanitize_content(rendered["content"])
    return rendered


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


class _NotebookMarkdown(_ImageRenderer):
    """Render notebook headings and collect matching TOC entries."""

    def __init__(self, toc_depth: int, mathjax_version: int) -> None:
        super().__init__(escape=False)
        self.toc_depth = toc_depth
        self.modern_math = mathjax_version in (3, 4)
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
        anchor = (
            ""
            if self.exclude_anchor_links
            else (
                f'<a class="anchor-link headerlink" href="#{target}">'
                f"{self.anchor_link_text}</a>"
            )
        )
        return f'<h{level} id="{target}">{text}{anchor}</h{level}>\n'

    def inline_math(self, body: str) -> str:
        """Render inline math with delimiters recognized by site runtimes."""
        if not self.modern_math:
            return super().inline_math(body)
        return f'<span class="arithmatex">\\({self.escape_html(body)}\\)</span>'

    def block_math(self, body: str) -> str:
        """Render display math in an explicit math region."""
        if not self.modern_math:
            return super().block_math(body)
        return f'<div class="arithmatex">\\[{self.escape_html(body)}\\]</div>'

    def latex_environment(self, name: str, body: str) -> str:
        """Keep AMS environments available to site-owned math processors."""
        content = super().latex_environment(name, body)
        if not self.modern_math:
            return content
        return f'<div class="arithmatex">{content}</div>'


def _latex_output(source: str) -> str:
    """Normalize LaTeX output delimiters for modern MathJax configurations."""
    source = source.strip()
    if source.startswith("$$") and source.endswith("$$"):
        source = f"\\[{source[2:-2]}\\]"
    elif source.startswith("$") and source.endswith("$"):
        source = f"\\({source[1:-1]}\\)"
    elif not source.startswith((r"\(", r"\[", r"\begin{")):
        source = f"\\[{source}\\]"
    return f'<div class="arithmatex">{mistune.escape(source)}</div>'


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
            if options["remove_tag_config"].get(name):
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
) -> tuple[str, list, str | None, dict[str, str | None], str]:
    """Return HTML, TOC, title, image dependencies, and a protection token."""
    source, language = _source(Path(path))
    app = _app(options, execute)
    # One renderer is shared across cells so heading IDs remain unique.
    renderer = _NotebookMarkdown(
        toc_depth=options["toc_depth"],
        mathjax_version=options["mathjax_version"],
    )
    markdown_parser = MarkdownWithMath(renderer=renderer)

    @pass_context
    def markdown_html(context: Context, source: str) -> str:
        """Render a cell with its own attachments and shared heading IDs."""
        renderer.attachments = context.get("cell", {}).get("attachments", {})
        return markdown_parser.render(source)

    mathjax_url = options["custom_mathjax_url"]
    if not mathjax_url:
        mathjax_url = _MATHJAX_URLS[options["mathjax_version"]]
    template_file = "notebook.html.j2"
    loaders: list[BaseLoader] = []
    if options["custom_template"]:
        custom = Path(options["custom_template"])
        template_file = custom.name
        # Local includes and assets are resolved first. The namespaced parent
        # remains available even when the custom file is named notebook.html.j2.
        loaders.extend(
            (
                FileSystemLoader(str(custom.parent)),
                PrefixLoader({"mkdocs_html": FileSystemLoader(str(TEMPLATES))}),
            )
        )
    exporter_options = dict(options["html_exporter_options"])
    # Input visibility is owned by show_input/no_input. Prompt options remain
    # available unless hiding is required by no_input or no_prompt.
    exclude_input = not options["show_input"] or options["no_input"]
    exporter_options["exclude_input"] = exclude_input
    if options["no_input"] or options["no_prompt"]:
        exporter_options.update(
            exclude_input_prompt=True, exclude_output_prompt=True
        )

    def preserve_html(value: Any) -> str:
        """Keep trusted notebook HTML and unencoded SVG output intact."""
        return value.decode() if isinstance(value, bytes) else str(value)

    sanitize = exporter_options.get("sanitize_html", False)
    html_token = secrets.token_hex(16)
    html = _NotebookExporter(
        config=app.config,
        template_name="lab",
        template_file=template_file,
        extra_template_paths=[str(TEMPLATES)],
        extra_loaders=loaders,
        filters={
            "highlight_code": _highlight(
                language, options["highlight_extra_classes"]
            ),
            "markdown2html": markdown_html,
            "protect_html": lambda content: _protect_html(content, html_token),
            "latex_output": _latex_output,
            "clean_html": clean_html if sanitize else preserve_html,
        },
        theme=options["theme"],
        mathjax_url=mathjax_url,
        **exporter_options,
    )
    renderer.embed_images = html.embed_images
    renderer.path = str(Path(path).absolute().parent)
    renderer.anchor_link_text = html.anchor_link_text
    renderer.exclude_anchor_links = html.exclude_anchor_links
    # Lexer options are forwarded when provided by the installed exporter.
    if html.has_trait("lexer_options"):
        renderer.lexer_options = html.lexer_options
    content = _export(
        html,
        source,
        {
            "metadata": {"path": str(Path(path).absolute().parent)},
            "zensical": {
                "include_requirejs": options["include_requirejs"],
                "source": path,
                "markdown_cell_processor": options["markdown_cell_processor"],
                "mathjax_version": options["mathjax_version"],
                "dark_scheme": options["dark_scheme"],
                "dark_selector": options["dark_selector"],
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
    return content, tokens, title, renderer.image_dependencies, html_token
