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

"""Compatibility entry point for notebook pages."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

import jupytext

logger = logging.getLogger(__name__)


def split_front_matter(source: str, path: str) -> tuple[str, str | None]:
    """Split a closed YAML frontmatter block from a Markdown cell.

    Return the remaining cell text and the fenced YAML source for the native
    metadata parser. Raise ValueError when the closing fence is missing.
    """
    normalized = source.removeprefix("\ufeff")
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.splitlines(keepends=True)
    if not lines or lines[0].rstrip(" \t\n") != "---":
        return source, None
    for index, line in enumerate(lines[1:], 1):
        if line.rstrip(" \t\n") in ("---", "..."):
            body = "".join(lines[index + 1 :]).lstrip("\n")
            front_matter = "".join(lines[: index + 1])
            return body, front_matter
    raise ValueError(
        f"Invalid notebook page metadata in '{path}': "
        "expected a closed YAML frontmatter block containing a mapping."
    )


def front_matter(path: str) -> str | None:
    """Return notebook page frontmatter for the native metadata pipeline."""
    notebook = jupytext.read(path)
    for cell in notebook.cells:
        if cell.cell_type == "markdown":
            return split_front_matter(cell.source, path)[1]
    return None


def matches(path: str, options: str) -> bool:
    """Match a source using the upstream plugin's path and Jupytext rules."""
    settings = json.loads(options)
    if not settings["enabled"]:
        return False
    source = Path(path)
    if source.suffix not in (".ipynb", ".py", ".md"):
        return False
    if any(source.match(pattern) for pattern in settings["ignore"]):
        return False
    if not any(source.match(pattern) for pattern in settings["include"]):
        return False
    if source.suffix == ".md":
        try:
            notebook = jupytext.read(path)
            metadata = notebook.get("metadata", {})
            if metadata.get("kernelspec", {}).get("language") != "python":
                return False
        except Exception:  # noqa: BLE001 - Match upstream's invalid Jupytext handling.
            return False
    return True


def render(  # noqa: PLR0917
    path: str,
    options: str,
    source: str | None = None,
    url: str | None = None,
    metadata: str = "{}",
    page_title: str | None = None,
    navigation_title: str | None = None,
) -> dict[str, Any]:
    """Return notebook HTML and page structure."""
    from zensical.compat import notebook  # noqa: PLC0415

    settings = json.loads(options)
    execute = _execute(path, settings)
    cache_path = None
    converted: dict[str, Any] | None = None
    # Templates can include arbitrary local files, so cached conversion is
    # bypassed when a custom template is configured.
    if settings["cache"] and not settings["custom_template"]:
        cache_path = _cache_path(
            settings["cache_dir"], _cache_key(path, settings, execute)
        )
        if cache_path.exists():
            converted = json.loads(cache_path.read_text(encoding="utf-8"))
            dependencies = {
                **converted.get("image_dependencies", {}),
                **converted.get("markdown_image_dependencies", {}),
            }
            unchanged = all(
                _image_digest(Path(name)) == digest
                for name, digest in dependencies.items()
            )
            if unchanged:
                logger.info("Cache hit: %s", path)
            else:
                converted = None
    write_cache = converted is None
    if converted is None:
        content, tokens, title, dependencies, html_token = notebook.render(
            path, settings, execute
        )
        converted = {
            "content": content,
            "toc_tokens": tokens,
            "title": title,
            "image_dependencies": dependencies,
            "html_token": html_token,
        }
    rendered: dict[str, Any]
    site_markdown = settings["markdown_cell_processor"] == "mkdocs"
    if site_markdown:
        if source is None or url is None:
            raise ValueError("Site Markdown requires source path and page URL")
        # Site extensions are run on nbconvert cache hits too.
        rendered = notebook.render_markdown(
            converted["content"],
            source,
            url,
            metadata,
            settings["toc_depth"],
            path=path,
            exporter_options=settings["html_exporter_options"],
            html_token=converted["html_token"],
            page_title=page_title,
            navigation_title=navigation_title,
            ignore_h1_titles=settings["ignore_h1_titles"],
        )
        dependencies = rendered.pop("image_dependencies")
        previous_images = converted.get("markdown_image_dependencies", {})
        write_cache |= dependencies != previous_images
        converted["markdown_image_dependencies"] = dependencies
    else:
        rendered = {
            "content": converted["content"],
            "toc": [_section(token) for token in converted["toc_tokens"]],
            "title": converted["title"],
            "meta": json.loads(metadata),
        }
    if settings["ignore_h1_titles"] and not site_markdown:
        rendered["title"] = None
    if settings["html_exporter_options"].get("sanitize_html", False):
        notebook.sanitize_toc(rendered["toc"])
    if cache_path is not None and write_cache:
        logger.info("Writing notebook cache: %s", path)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(converted), encoding="utf-8")
    return rendered


def finalize(docs_root: str, options: str) -> None:
    """Remove cache entries not used by the current complete build."""
    settings = json.loads(options)
    if not settings["cache"] or settings["custom_template"]:
        return
    cache_dir = Path(settings["cache_dir"])
    if not cache_dir.is_dir():
        return
    docs = Path(docs_root)
    used = set()
    for source in docs.rglob("*"):
        if (
            source.is_file()
            and not any(
                part.startswith(".") for part in source.relative_to(docs).parts
            )
            and matches(str(source), options)
        ):
            key = _cache_key(
                str(source), settings, _execute(str(source), settings)
            )
            used.add(_cache_path(settings["cache_dir"], key))
    for entry in cache_dir.glob("*.json"):
        if entry not in used:
            entry.unlink()


def _execute(path: str, settings: dict[str, Any]) -> bool:
    return settings["execute"] and not any(
        Path(path).match(pattern) for pattern in settings["execute_ignore"]
    )


def _image_digest(path: Path) -> str | None:
    """Fingerprint an image, including a missing or unreadable image."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _cache_key(path: str, settings: dict[str, Any], execute: bool) -> str:
    """Hash the source, rendering options, and template version."""
    keys = (
        "kernel_name",
        "theme",
        "dark_scheme",
        "dark_selector",
        "allow_errors",
        "show_input",
        "no_input",
        "no_prompt",
        "remove_tag_config",
        "highlight_extra_classes",
        "include_requirejs",
        "mathjax_version",
        "custom_mathjax_url",
        "toc_depth",
        "markdown_cell_processor",
        "html_exporter_options",
    )
    digest = hashlib.sha256(b"zensical-notebook-v8\0")
    # Different source-local data may be read by identical notebooks.
    digest.update(str(Path(path).absolute()).encode())
    digest.update(b"\0")
    digest.update(Path(path).read_bytes())
    digest.update(
        json.dumps(
            {"execute": execute, **{key: settings[key] for key in keys}},
            sort_keys=True,
        ).encode()
    )
    return digest.hexdigest()


def _cache_path(directory: str, key: str) -> Path:
    return Path(directory) / f"{key}.json"


def _section(token: dict[str, Any]) -> dict[str, Any]:
    """Convert Python-Markdown TOC tokens to Zensical page sections."""
    label = token.get("data-toc-label") or token["name"]
    return {
        "title": label,
        "content": token.get("html", label),
        "id": token["id"],
        "url": f"#{token['id']}",
        "level": token["level"],
        "children": [_section(child) for child in token["children"]],
    }
