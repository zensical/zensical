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

import fnmatch
import functools
import hashlib
import importlib
import json
import os
import pickle
import re
import sys
import warnings
from datetime import datetime
from importlib.metadata import EntryPoint, entry_points
from importlib.util import find_spec
from pathlib import Path
from string import Formatter
from typing import IO, TYPE_CHECKING, Any, cast
from urllib.parse import urljoin, urlsplit, urlunsplit

import yaml
from click import ClickException
from tomli import load as toml_load
from yaml import Loader, YAMLError
from yaml.constructor import ConstructorError
from zensical_ui import get_theme_dir as get_ui_theme_dir

from zensical.compat.mkdocstrings import _python_handler_has_backlinks
from zensical.extensions.autorefs import AutorefsExtension
from zensical.extensions.emoji import to_svg, twemoji
from zensical.extensions.glightbox import GlightboxExtension
from zensical.extensions.include_markdown import (
    IncludeMarkdownConfig,
    IncludeMarkdownExtension,
)
from zensical.extensions.macros import MacrosExtension
from zensical.extensions.markdownextradata import (
    MarkdownExtraDataExtension,
    iter_data_files,
    load_extra_data,
)
from zensical.extensions.media import MediaExtension
from zensical.extensions.mkdocstrings import MkdocstringsExtension
from zensical.extensions.table_reader import TABLE_READERS, TableReaderExtension
from zensical.zensical import _validate_timezone

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator


# ----------------------------------------------------------------------------
# Globals
# ----------------------------------------------------------------------------


_CONFIG: dict[str, Any] | None = None
"""
Global configuration to pick up later for parsing Markdown.

Since MkDocs uses YAML as a configuration format, the configuration can contain
references to functions or other Python objects, for which we don't have any
representation in Rust. Thus, we just keep the configuration on the Python
side, and use it directly when needed. It's a hack but will do for now.
"""

# ----------------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------------


DEFAULT_MARKDOWN_EXTENSIONS = {
    "abbr": {},
    "admonition": {},
    "attr_list": {},
    "def_list": {},
    "footnotes": {},
    "md_in_html": {},
    "toc": {"permalink": True},
    "pymdownx.arithmatex": {"generic": True},
    "pymdownx.betterem": {},
    "pymdownx.caret": {},
    "pymdownx.details": {},
    "pymdownx.emoji": {
        "emoji_generator": to_svg,
        "emoji_index": twemoji,
    },
    "pymdownx.highlight": {
        "anchor_linenums": True,
        "line_spans": "__span",
        "pygments_lang_class": True,
    },
    "pymdownx.inlinehilite": {},
    "pymdownx.keys": {},
    "pymdownx.magiclink": {},
    "pymdownx.mark": {},
    "pymdownx.smartsymbols": {},
    "pymdownx.superfences": {
        "custom_fences": [{"name": "mermaid", "class": "mermaid"}]
    },
    "pymdownx.tabbed": {
        "alternate_style": True,
        "combine_header_slug": True,
    },
    "pymdownx.tasklist": {"custom_checkbox": True},
    "pymdownx.tilde": {},
}

# Supported MkDocs plugins and their recognized but unimplemented options.
# Discard these before validation, hashing and forwarding to native modules or
# Markdown extensions. Empty tuples mark plugins with no ignored options.
_PLUGIN_UNSUPPORTED_OPTIONS = {
    "api-autonav": (),
    "autorefs": (),
    "awesome-nav": (),
    "blog": (),
    "callouts": (
        "aliases",
        "breakless_lists",
        "title_from_first_bold",
    ),
    "exclude": (),
    "gh-admonitions": (),
    "git-authors": (),
    "git-revision-date-localized": (),
    "glightbox": (
        "touchNavigation",
        "loop",
        "effect",
        "slide_effect",
        "zoomable",
        "draggable",
        "background",
        "shadow",
    ),
    "include-markdown": (
        "trailing_newlines",
        "comments",
        "rewrite_relative_urls",
        "heading_offset",
        "order",
        "start",
        "end",
        "exclude",
        "cache",
        "cache_dir",
        "recursive",
    ),
    "mkdocs-jupyter": (),
    "literate-nav": (),
    "llmstxt": (),
    "macros": (),
    "mkdocs-nav-weight": (),
    "markdown-exec": (),
    "markdownextradata": (),
    "meta": (),
    "meta-descriptions": (),
    "mike": (
        "css_dir",
        "javascript_dir",
    ),
    "minify": (),
    "mkdocs-audio": (),
    "mkdocs-autoapi": (),
    "mkdocs-video": (),
    "mkdocstrings": (
        # TODO: Merge the removed plugin watch setting into project.watch.
        "watch",
    ),
    "offline": (),
    "optimize": (),
    "privacy": (),
    "redirects": (),
    "rss": (),
    "search": (
        "fields",
        "indexing",
        "jieba_dict",
        "jieba_dict_user",
        "lang",
        "min_search_length",
        "pipeline",
        "prebuild_index",
    ),
    "social": (),
    "table-reader": (),
    "tags": (
        "tags_compare",
        "tags_compare_reverse",
        "tags_pages_compare",
        "tags_pages_compare_reverse",
        "tags_file",
        "tags_extra_files",
        "export",
        "export_file",
        "export_only",
    ),
}

# Tags options forwarded to the native configuration after Python removes
# recognized but unimplemented options.
_TAGS_SUPPORTED_OPTIONS = {
    "enabled",
    "filters",
    "tags",
    "tags_slugify",
    "tags_slugify_separator",
    "tags_slugify_format",
    "tags_hierarchy",
    "tags_hierarchy_separator",
    "tags_sort_by",
    "tags_sort_reverse",
    "tags_name_property",
    "tags_name_variable",
    "tags_allowed",
    "listings",
    "listings_map",
    "listings_sort_by",
    "listings_sort_reverse",
    "listings_tags_sort_by",
    "listings_tags_sort_reverse",
    "listings_directive",
    "listings_layout",
    "listings_toc",
    "shadow",
    "shadow_on_serve",
    "shadow_tags",
    "shadow_tags_prefix",
    "shadow_tags_suffix",
}


# ----------------------------------------------------------------------------
# Classes
# ----------------------------------------------------------------------------


def _extension_alias(name: str) -> str:
    """Translate compatibility aliases in Python module references."""
    for prefix in ("material.extensions", "materialx"):
        if name == prefix or name.startswith(prefix + "."):
            return "zensical.extensions" + name[len(prefix) :]
    return name


class _ConfigLoader(Loader):
    def find_python_name(self, name: str, mark: Any) -> Any:
        """Resolve Python names with the supported extension aliases."""
        # This PyYAML constructor helper is omitted from its type stubs.
        return super().find_python_name(  # ty:ignore[unresolved-attribute]
            _extension_alias(name), mark
        )


def _merge_inherited(parent: dict, child: dict) -> dict:
    """Merge inherited mappings while replacing child lists and scalars."""
    # In MkDocs inheritance, mappings are merged and lists are replaced.
    for key, value in child.items():
        if isinstance(parent.get(key), dict) and isinstance(value, dict):
            parent[key] = _merge_inherited(parent[key], value)
        else:
            parent[key] = value
    return parent


class ConfigurationError(ClickException):
    """Configuration resolution or validation failed."""


# ----------------------------------------------------------------------------
# Functions
# ----------------------------------------------------------------------------


def parse_config(path: str) -> dict:
    """Parse configuration file."""
    # Decide by extension; no need to convert to Path
    _, ext = os.path.splitext(path)
    if ext.lower() == ".toml":
        return parse_zensical_config(path)
    return parse_mkdocs_config(path)


def parse_zensical_config(path: str) -> dict:
    """Parse zensical.toml configuration file."""
    global _CONFIG  # noqa: PLW0603
    with open(path, "rb") as f:
        config = toml_load(f)
    if "project" in config:
        config = config["project"]

    # Apply defaults and return parsed configuration
    _CONFIG = _apply_defaults(config, path)
    return _CONFIG


def parse_mkdocs_config(path: str) -> dict:
    """Parse mkdocs.yml configuration file."""
    global _CONFIG  # noqa: PLW0603
    with open(path, encoding="utf-8") as f:
        config = _yaml_load(f)

    # Apply defaults and return parsed configuration
    _CONFIG = _apply_defaults(config, path)
    return _CONFIG


def get_config() -> dict:
    """Return configuration."""
    # We assume this function is only called after populating `_CONFIG`.
    return _CONFIG  # ty:ignore[invalid-return-type]


def _yaml_load(source: IO) -> dict[str, Any]:
    """Load configuration file, resolve environment variables and parent files.

    Note that INHERIT is only a bandaid that was introduced to allow for some
    degree of modularity, but with serious shortcomings. Zensical will use a
    different approach in the future, which will allow for composable and
    environment-specific configuration.
    """
    _ConfigLoader.add_constructor("!ENV", _construct_env_tag)
    try:
        config = yaml.load(source.read(), Loader=_ConfigLoader)  # noqa: S506
    except YAMLError as e:
        raise ConfigurationError(
            f"Encountered an error parsing the configuration file: {e}"
        ) from e
    if config is None:
        return {}

    # Try to resolve inherited configuration file
    if "INHERIT" in config and not isinstance(source, str):
        relpath = config.pop("INHERIT")
        abspath = os.path.normpath(
            os.path.join(os.path.dirname(source.name), relpath)
        )
        if not os.path.exists(abspath):
            raise ConfigurationError(
                f"Inherited config file '{relpath}' "
                f"doesn't exist at '{abspath}'."
            )
        with open(abspath, encoding="utf-8") as fd:
            parent = _yaml_load(fd)
        config = _merge_inherited(parent, config)

    # Return resulting configuration
    return config


def _construct_env_tag(
    loader: yaml.Loader,
    node: yaml.ScalarNode | yaml.SequenceNode | yaml.MappingNode,
) -> Any:
    """Assign value of ENV variable referenced at node.

    MkDocs supports the use of !ENV to reference environment variables in YAML
    configuration files. We won't likely support this in Zensical, but for now
    we need it to build MkDocs projects. Zensical will use a different approach
    to create environment-specific configuration in the future.

    Licensed under MIT
    Copyright (c) 2020 Waylan Limberg
    Taken and adapted from
        https://github.com/waylan/pyyaml-env-tag/blob/master/yaml_env_tag.py
    """
    default = None

    # Handle !ENV <name>
    if isinstance(node, yaml.nodes.ScalarNode):
        vars = [loader.construct_scalar(node)]

    # Handle !ENV [<name>, <fallback>]
    elif isinstance(node, yaml.nodes.SequenceNode):
        child_nodes = node.value
        if len(child_nodes) > 1:
            default = loader.construct_object(child_nodes[-1])
            child_nodes = child_nodes[:-1]
        # Env Vars are resolved as string values, ignoring (implicit) types.
        vars = [loader.construct_scalar(child) for child in child_nodes]
    else:
        raise ConstructorError(
            context=f"expected a scalar or sequence node, but found {node.id}",
            context_mark=node.start_mark,
        )

    # Resolve environment variable
    for var in vars:
        if var in os.environ:
            value = os.environ[var]
            # Resolve value to Python type using YAML's implicit resolvers
            tag = loader.resolve(yaml.nodes.ScalarNode, value, (True, False))
            return loader.construct_object(yaml.nodes.ScalarNode(tag, value))

    # Otherwise return default
    return default


# ----------------------------------------------------------------------------


@functools.cache
def get_themes() -> dict[str, EntryPoint]:
    """Return available themes.

    This function adds support for using MkDocs themes with Zensical, including
    derived themes. There's currently no plan to add `zensical.*` entrypoints,
    since the theming system will undergo a major revision with the addition
    of the component system. This will make theming simpler and modular.
    """
    themes: dict[str, EntryPoint] = {}
    for entry_point in entry_points(group="mkdocs.themes"):
        themes[entry_point.name] = entry_point

    # Return themes
    return themes


def get_builtin_theme_dir() -> str:
    """Return the built-in theme directory."""
    return get_ui_theme_dir()


def get_theme_dir(name: str) -> str:
    """Return the theme directory."""
    # Zensical's default theme is the replacement for the `material` theme, so
    # make sure to use the built-in theme when `material` is specified.
    # We also reserve the `zensical` theme name to the same effect.
    if name in ("material", "zensical"):
        return get_builtin_theme_dir()

    # Otherwise, check for installed themes - note that because of minijinja,
    # theme might need to be adjusted. This functionality is primarily intended
    # for extending the `material` theme, as some users did, and allow to move
    # overrides into an installable python package.
    themes = get_themes()
    if name not in themes:
        raise ConfigurationError(
            f"Theme '{name}' is not installed. "
            f"Available themes are: {', '.join(themes.keys())}"
        )
    return os.path.dirname(os.path.abspath(themes[name].load().__file__))


def get_custom_theme_dir(path: str, config_path: str) -> str:
    """Return the custom theme directory."""
    theme_dir = os.path.normpath(
        os.path.join(os.path.dirname(config_path), path)
    )

    # Validate that custom theme directory exists
    if not os.path.isdir(theme_dir):
        raise ConfigurationError(
            f"Custom theme directory does not exist: {theme_dir}"
        )
    return theme_dir


def _yaml_load_theme_config(source: IO) -> dict[str, Any]:
    _ConfigLoader.add_constructor("!ENV", _construct_env_tag)
    try:
        config = yaml.load(source, Loader=_ConfigLoader)  # noqa: S506
    except YAMLError as e:
        raise ConfigurationError(
            f"Encountered an error parsing the theme configuration file: {e}"
        ) from e
    if config is None:
        return {}
    return config


def _static_templates(*configs: dict[str, Any]) -> list[str]:
    """Collect and validate static template names in declaration order."""
    names = []
    for config in configs:
        values = config.get("static_templates", [])
        if not isinstance(values, list) or any(
            not isinstance(value, str) for value in values
        ):
            raise ConfigurationError(
                "theme.static_templates must be a list of strings"
            )
        names.extend(values)
    return list(dict.fromkeys(names))


def _load_theme_config(theme_dir: str) -> tuple[dict[str, Any], list[str]]:
    # Keep track of the theme directories,
    # so that we can pass them up to Minijinja.
    theme_dirs = [theme_dir]

    if (theme_config_file := Path(theme_dir, "mkdocs_theme.yml")).is_file():
        # We found a theme configuration file (mkdocs_theme.yml).
        with theme_config_file.open(encoding="utf-8") as file:
            theme_config = _yaml_load_theme_config(file)
            if extends := theme_config.pop("extends", None):
                # This theme extends another theme,
                # so we load this parent theme's configuration (recursively)
                # and merge the current theme's configuration into it.
                parent_theme_dir = get_theme_dir(extends)
                parent_config, parent_dirs = _load_theme_config(
                    parent_theme_dir
                )
                static_templates = _static_templates(
                    parent_config, theme_config
                )
                parent_config.update(theme_config)
                parent_config["static_templates"] = static_templates
                theme_dirs.extend(parent_dirs)
                return parent_config, theme_dirs
            # Otherwise we just return the current theme configuration.
            return theme_config, theme_dirs

    # No theme configuration.
    return {}, theme_dirs


# ----------------------------------------------------------------------------


def _validate_core_settings(config: dict) -> list[str]:
    """Validate core types before defaults can coerce input values."""
    string_settings = {
        "site_name",
        "site_url",
        "site_description",
        "site_author",
        "docs_dir",
        "site_dir",
        "dev_addr",
        "copyright",
        "repo_url",
        "repo_name",
        "edit_uri",
        "edit_uri_template",
        "remote_branch",
        "remote_name",
        "exclude_docs",
        "draft_docs",
        "not_in_nav",
    }
    list_settings = {
        "watch",
        "extra_css",
        "extra_javascript",
        "extra_templates",
        "nav",
    }
    bool_settings = {"strict", "use_directory_urls"}
    known = (
        string_settings
        | list_settings
        | bool_settings
        | {
            "theme",
            "extra",
            "plugins",
            "markdown_extensions",
            "validation",
            "hooks",
            "google_analytics",
            "pages",
            "config_file_path",
            "mdx_configs",
        }
    )
    types: dict[str, type] = dict.fromkeys(string_settings, str)
    types.update(dict.fromkeys(list_settings, list))
    types.update(dict.fromkeys(bool_settings, bool))
    types["extra"] = dict
    diagnostics = []
    for key, value in config.items():
        if key not in known:
            message = f"Unrecognised configuration name: '{key}'"
            diagnostics.append(message)
            warnings.warn(message, stacklevel=3)
            if config.get("strict") is True:
                raise ConfigurationError(
                    f"Unrecognised configuration name in strict mode: '{key}'"
                )
        invalid_theme = value is not None and not isinstance(value, (str, dict))
        if key == "theme" and invalid_theme:
            raise ConfigurationError("theme must be a string or mapping")
        expected = types.get(key)
        if expected is not None:
            invalid = value is not None and not isinstance(value, expected)
            if invalid or (key == "site_name" and value is None):
                raise ConfigurationError(
                    f"'{key}' must be a {expected.__name__}"
                )
    return diagnostics


def _apply_defaults(config: dict, path: str) -> dict:
    """Apply default settings in configuration.

    Note that this is loosely based on the defaults that MkDocs sets in its own
    configuration system, which we won't port for compatibility right now, as
    well as the defaults that are set in Material for MkDocs for theme- and
    extra-level settings.

    We must set all properties, as well as nested properties to `None`, or PyO3
    will refuse to convert them, as the key must definitely exist.
    """
    config_warnings = _validate_core_settings(config)
    config["config_warnings"] = config_warnings
    config["root_dir"] = os.path.dirname(path)
    project_root = Path(config["root_dir"]).resolve()

    if "site_name" not in config:
        raise ConfigurationError("Missing required setting: site_name")

    # Set site directory
    set_default(config, "site_dir", "site", str)
    if config["site_dir"] == "":
        raise ConfigurationError("site_dir must not be empty")
    site_dir = Path(config["site_dir"])
    if site_dir.is_absolute():
        site_dir = site_dir.resolve()
    else:
        site_dir = project_root.joinpath(site_dir).resolve()
    if not site_dir.is_relative_to(project_root):
        raise ConfigurationError("site_dir must be within project root")

    # Set docs directory
    set_default(config, "docs_dir", "docs", str)
    if config["docs_dir"] == "":
        raise ConfigurationError("docs_dir must not be empty")
    docs_dir = Path(config["docs_dir"])
    if docs_dir.is_absolute():
        raise ConfigurationError("docs_dir must be a relative path")
    docs_dir = project_root.joinpath(docs_dir).resolve()
    if not docs_dir.is_relative_to(project_root):
        raise ConfigurationError("docs_dir must be within project root")

    # Root-level documentation remains supported by the existing path policy.
    # Other overlap is rejected before native output cleanup can reach sources.
    output_contains_sources = docs_dir.is_relative_to(site_dir)
    sources_contain_output = (
        docs_dir != project_root and site_dir.is_relative_to(docs_dir)
    )
    if output_contains_sources or sources_contain_output:
        raise ConfigurationError(
            "site_dir and docs_dir must be different "
            "and must not contain one another"
        )

    # Validate that docs directory exists
    if not docs_dir.is_dir():
        raise ConfigurationError(f"Docs directory does not exist: {docs_dir}")

    # Set defaults for core settings
    set_default(config, "site_url", None, str)
    set_default(config, "site_description", None, str)
    set_default(config, "site_author", None, str)
    set_default(config, "use_directory_urls", True, bool)
    set_default(config, "strict", False, bool)
    set_default(config, "dev_addr", "localhost:8000", str)
    set_default(config, "copyright", None, str)
    set_default(config, "watch", [], list)

    # Keep file patterns as text for native configuration and template access.
    for setting in ("exclude_docs", "draft_docs", "not_in_nav"):
        value = config.setdefault(setting, None)
        if value is not None and not isinstance(value, str):
            raise ConfigurationError(f"'{setting}' must be a multiline string.")

    # Validate watch setting
    if not all(isinstance(path, str) for path in config["watch"]):
        raise ConfigurationError("'watch' entries must be strings.")

    for watch_path in config["watch"]:
        if not project_root.joinpath(watch_path).exists():
            raise ConfigurationError(f"Watch path does not exist: {watch_path}")

    # Set defaults for versioning with mike
    set_default(config, "remote_branch", "gh-pages", str)
    set_default(config, "remote_name", "origin", str)

    # Set defaults for repository settings
    set_default(config, "repo_url", None, str)
    set_default(config, "repo_name", None, str)
    set_default(config, "edit_uri_template", None, str)
    set_default(config, "edit_uri", None, str)

    # Absolute URLs are required by MkDocs; empty values remain accepted.
    for setting in ("site_url", "repo_url"):
        value = config.get(setting)
        if value:
            try:
                parsed = urlsplit(value)
            except ValueError as error:
                raise ConfigurationError(
                    f"Invalid {setting}: {error}"
                ) from error
            if not parsed.scheme or not parsed.netloc:
                raise ConfigurationError(
                    f"{setting} must include a scheme and host"
                )
            if setting == "site_url" and not parsed.path.endswith("/"):
                parsed = parsed._replace(path=parsed.path + "/")
            config[setting] = urlunsplit(parsed)

    # Set defaults for repository name settings
    repo_names = {
        "github.com": "GitHub",
        "gitlab.com": "GitLab",
        "bitbucket.org": "Bitbucket",
    }
    # Forward slashes are required in edit URLs on every platform.
    rel_docs_dir = docs_dir.relative_to(project_root).as_posix()
    edit_uris = {
        "github.com": f"edit/master/{rel_docs_dir}",
        "gitlab.com": f"edit/master/{rel_docs_dir}",
        "bitbucket.org": f"src/default/{rel_docs_dir}",
    }
    repo_url = config.get("repo_url")
    if repo_url:
        host = urlsplit(repo_url).netloc.lower()
        if not config.get("repo_name"):
            if host in repo_names:
                set_default(config, "repo_name", repo_names[host], str)
            elif host:
                config["repo_name"] = host.split(".")[0].title()
        if host in edit_uris:
            set_default(config, "edit_uri", edit_uris[host], str)

    # Remove trailing slash from edit_uri if present
    edit_uri = config.get("edit_uri")
    if isinstance(edit_uri, str) and edit_uri.endswith("/"):
        config["edit_uri"] = edit_uri.rstrip("/") or edit_uri

    # Set defaults for theme font settings
    if "theme" in config and isinstance(config["theme"], str):
        config["theme"] = {"name": config["theme"]}
    elif config.get("theme") is None:
        config["theme"] = {}

    font_explicit = "font" in config["theme"]
    configured_icons = config["theme"].get("icon")
    logo_icon_explicit = (
        isinstance(configured_icons, dict)
        and configured_icons.get("logo") is not None
    )

    # Set defaults for custom theme directory
    set_default(config["theme"], "custom_dir", None, str)

    # Load theme configuration
    if config["theme"].get("custom_dir"):
        theme_dir = get_custom_theme_dir(config["theme"]["custom_dir"], path)
        theme_config, theme_dirs = _load_theme_config(theme_dir)
        if (
            len(theme_dirs) == 1
            and (theme_name := config["theme"].get("name", "material"))
            is not None
        ):
            # Custom theme doesn't extend another theme,
            # but user specified a theme name in configuration,
            # so we use it as base theme.
            theme_dir = get_theme_dir(theme_name)
            base_theme_config, base_theme_dirs = _load_theme_config(theme_dir)
            static_templates = _static_templates(
                base_theme_config, theme_config
            )
            theme_config = {**base_theme_config, **theme_config}
            theme_config["static_templates"] = static_templates
            theme_dirs = theme_dirs + base_theme_dirs
    else:
        # No custom theme directory
        theme_dir = get_theme_dir(config["theme"].get("name") or "material")
        theme_config, theme_dirs = _load_theme_config(theme_dir)

    # Store theme directories for Minijinja and merge theme configuration
    config["theme_dirs"] = theme_dirs
    static_templates = _static_templates(
        {"static_templates": ["404.html", "sitemap.xml"]},
        theme_config,
        config["theme"],
    )
    config["theme"] = {**theme_config, **config["theme"]}

    theme: dict[str, Any] = config["theme"]
    theme["font_explicit"] = font_explicit

    # Set defaults for theme name
    # (we do this after loading the theme configuration
    # so that explicitly setting the name to null
    # tells the system not to extend the Material theme)
    set_default(theme, "name", None, str)

    # Set variant and fonts for variant
    set_default(theme, "variant", "modern", str)
    if theme.get("variant") == "modern":
        font = {"text": "Inter", "code": "JetBrains Mono"}
    else:
        font = {"text": "Roboto", "code": "Roboto Mono"}

    # Ensure presence of static templates
    theme["static_templates"] = static_templates

    # Set defaults for theme settings
    set_default(theme, "language", "en", str)
    set_default(theme, "direction", None, str)
    set_default(theme, "features", [], list)
    set_default(theme, "favicon", "assets/images/favicon.png", str)
    set_default(theme, "logo", None, str)

    # Set defaults for theme font settings
    theme.setdefault("font", {})
    if isinstance(theme["font"], dict):
        set_default(theme["font"], "text", font["text"], str)
        set_default(theme["font"], "code", font["code"], str)

    # Set defaults for theme icons
    icon = set_default(theme, "icon", {}, dict)
    icon["logo_explicit"] = logo_icon_explicit
    set_default(icon, "repo", None, str)
    set_default(icon, "annotation", None, str)
    set_default(icon, "tag", {}, dict)
    blog = set_default(icon, "blog", {}, dict)
    if theme.get("variant") == "modern":
        set_default(icon, "logo", "lucide/book-open", str)
        set_default(icon, "edit", "lucide/file-pen", str)
        set_default(icon, "view", "lucide/file-code-2", str)
        set_default(icon, "top", "lucide/circle-arrow-up", str)
        set_default(icon, "share", "lucide/share-2", str)
        set_default(icon, "menu", "lucide/menu", str)
        set_default(icon, "alternate", "lucide/languages", str)
        set_default(icon, "search", "lucide/search", str)
        set_default(icon, "close", "lucide/x", str)
        set_default(icon, "previous", "lucide/arrow-left", str)
        set_default(icon, "next", "lucide/arrow-right", str)
        set_default(blog, "back", "lucide/arrow-left", str)
        set_default(blog, "date", "lucide/calendar-days", str)
        set_default(blog, "date_updated", "lucide/calendar-clock", str)
        set_default(blog, "categories", "lucide/library", str)
        set_default(blog, "readtime", "lucide/clock", str)
    else:
        set_default(icon, "logo", None, str)
        set_default(icon, "edit", None, str)
        set_default(icon, "view", None, str)
        set_default(icon, "top", None, str)
        set_default(icon, "share", None, str)
        set_default(icon, "menu", None, str)
        set_default(icon, "alternate", None, str)
        set_default(icon, "search", None, str)
        set_default(icon, "close", None, str)
        set_default(icon, "previous", None, str)
        set_default(icon, "next", None, str)
        set_default(blog, "back", "material/arrow-left", str)
        set_default(blog, "date", "material/calendar", str)
        set_default(blog, "date_updated", "material/calendar-clock", str)
        set_default(blog, "categories", "material/bookshelf", str)
        set_default(blog, "readtime", "material/clock-outline", str)

    # Set defaults for theme admonition icons
    admonition = set_default(icon, "admonition", {}, dict)
    if isinstance(admonition, dict):
        icon["admonition"] = {
            str(key): str(value)
            for key, value in admonition.items()
            if value is not None
        }

    # Set defaults for theme palette settings and normalize to list
    palette = theme.setdefault("palette", [])
    if isinstance(palette, dict):
        palette = [palette]
        theme["palette"] = palette

    # Set defaults for each palette entry
    for entry in palette:
        set_default(entry, "media", None, str)
        set_default(entry, "scheme", None, str)
        set_default(entry, "primary", None, str)
        set_default(entry, "accent", None, str)
        set_default(entry, "toggle", None, dict)

        # Set defaults for palette toggle
        toggle = entry.get("toggle")
        if toggle:
            set_default(toggle, "icon", None, str)
            set_default(toggle, "name", None, str)

    # Set defaults for extra settings
    if "extra" in config and not isinstance(config["extra"], dict):
        raise ConfigurationError(
            "The 'extra' setting must be a mapping/dictionary."
        )
    extra = set_default(config, "extra", {}, dict)

    if "polyfills" in extra and not isinstance(extra["polyfills"], list):
        raise ConfigurationError(
            "The 'extra.polyfills' setting must be a list."
        )
    set_default(extra, "polyfills", [], list)

    # Ensure all non-existent values are all empty strings (for now)
    config["extra"] = cast("dict[str, Any]", _convert_extra(extra))
    config["extra"]["polyfills"] = _convert_extra_javascript(
        config["extra"]["polyfills"], infer_polyfill_modules=True
    )

    # Set defaults for extra files
    set_default(config, "extra_css", [], list)
    set_default(config, "extra_templates", [], list)

    # Generate navigation if not defined, and convert
    nav = [] if config.get("nav") is None else config["nav"]
    config["nav"] = _convert_nav(nav)
    config["extra_javascript"] = _convert_extra_javascript(
        config.setdefault("extra_javascript", [])
    )

    # Initialize defaults for validation
    validation = {
        "unresolved_references": False,
        "unresolved_footnotes": False,
        "unused_definitions": False,
        "unused_footnotes": False,
        "shadowed_definitions": False,
        "shadowed_footnotes": False,
        "invalid_links": True,
        "invalid_link_anchors": True,
        "absolute_links_relative_to_docs": False,
    }

    # Map MkDocs validation configuration to ours - note that we only support
    # validation of links right now, as navigation will change significantly
    if "validation" in config:
        if isinstance(config["validation"], bool):
            config["validation"] = {
                "invalid_links": config["validation"],
                "invalid_link_anchors": config["validation"],
            }

        # Hoist links configuration to the top level, if present
        input = config["validation"]
        if "links" in input:
            input.update(input.pop("links"))

        # We only support a subset of MkDocs' validation settings, so we ignore
        # the ones we don't support. We also map info to warn for simplicity.
        if "not_found" in input:
            validation["invalid_links"] = input["not_found"] != "ignore"
        if "anchors" in input:
            validation["invalid_link_anchors"] = input["anchors"] != "ignore"
        if "absolute_links" in input:
            validation["absolute_links_relative_to_docs"] = (
                input["absolute_links"] == "relative_to_docs"
            )

        # Our own keys override the ones we map from MkDocs, so we apply them
        # after mapping the MkDocs keys
        for key in validation:
            if key in input:
                validation[key] = bool(input[key])

    # Set validation
    config["validation"] = validation

    # Markdown extensions and their configuration are normalized.
    markdown_extensions, mdx_configs = _convert_markdown_extensions(
        config.get("markdown_extensions", DEFAULT_MARKDOWN_EXTENSIONS)
    )
    config["markdown_extensions"] = markdown_extensions
    config["mdx_configs"] = mdx_configs

    # Now, since YAML supports using Python tags to resolve functions, we need
    # to support the same for when we load TOML. This is a bandaid, and we will
    # find a better solution, once we work on configuration management, but for
    # now this should be sufficient.
    _resolve_pymdownx_emoji(config)
    _resolve_pymdownx_inlinehilite(config)
    _resolve_pymdownx_superfences(config)
    _resolve_pymdownx_tabbed(config)
    _resolve_pymdownx_blocks_tab(config)
    _resolve_toc(config)

    # Ensure the table of contents title is initialized, as it's used inside
    # the template, and the table of contents extension is always defined
    config["mdx_configs"]["toc"].setdefault("title", None)
    config["mdx_configs_hash"] = _hash(mdx_configs)

    # Convert plugins configuration
    config["plugins"] = _convert_plugins(config.get("plugins", []), config)

    # Map plugins configuration to Markdown extensions
    _shim_mkdocstrings(config)
    _shim_autorefs(config)
    _shim_callouts(config)
    _shim_gh_admonitions(config)
    _shim_markdown_exec(config)
    _shim_glightbox(config)
    _shim_media(config)
    _shim_macros(config)
    _shim_markdownextradata(config)
    _shim_table_reader(config)
    _shim_include_markdown(config)

    # List files along with their hashes, so we can rebuild when they change
    watched_files = (
        _list_sources(config, path)  # mkdocstrings
        | _list_snippet_files(config, path)  # pymdownx.snippets
        | _list_macros_files(config, path)  # macros
        | _list_markdownextradata_files(config)  # markdownextradata
        | _list_llmstxt_files(config)  # llmstxt
        | _list_watch_files(config, path)  # watch
    )

    # Rust already watches the theme directories and the config file.
    theme_files = _list_templates(config)
    excluded_files = {Path(path).resolve() for path, _ in theme_files}
    excluded_files.add(Path(path).resolve())
    config["watched_files"] = sorted(
        (file_path, mtime)
        for file_path, mtime in watched_files
        if Path(file_path).resolve() not in excluded_files
    )

    # Hash all templates, so we rebuild if something changes
    config["template_hash"] = _hash(theme_files)

    # Include Python-only plugin settings in rebuilds. Unsupported plugins and
    # ignored legacy options have already been discarded during normalization.
    config["plugins_hash"] = _hash(config["plugins"])

    return config


def set_default(
    entry: dict, key: str, default: Any, data_type: type | None = None
) -> Any:
    """Set a key to a default value if it isn't set.

    Optionally cast it to the specified data type.
    """
    if key in entry and entry[key] is None:
        del entry[key]

    # Set the default value if the key is not present
    entry.setdefault(key, default)

    # Optionally cast the value to the specified data type
    if data_type is not None and entry[key] is not None:
        try:
            entry[key] = data_type(entry[key])
        except (ValueError, TypeError) as e:
            raise ValueError(
                f"Failed to cast key '{key}' to {data_type}: {e}"
            ) from e

    # Return the resulting value
    return entry[key]


def _hash(data: Any) -> int:
    """Compute a hash for the given data."""
    hash = hashlib.sha1(pickle.dumps(data))  # noqa: S324
    return int(hash.hexdigest(), 16) % (2**64)


# ----------------------------------------------------------------------------


def _resolve(symbol: str) -> Any:
    """Resolve a symbol to its corresponding Python object."""
    module_path, func_name = _extension_alias(symbol).rsplit(".", 1)
    module = importlib.import_module(module_path)
    return getattr(module, func_name)


def _resolve_pymdownx_emoji(config: dict[str, Any]) -> None:
    # Emoji extension: resolve emoji generator and index functions
    emoji = config["mdx_configs"].get("pymdownx.emoji", {})
    if isinstance(emoji.get("emoji_generator"), str):
        emoji["emoji_generator"] = _resolve(emoji.get("emoji_generator"))
    if isinstance(emoji.get("emoji_index"), str):
        emoji["emoji_index"] = _resolve(emoji.get("emoji_index"))


def _resolve_pymdownx_inlinehilite(config: dict[str, Any]) -> None:
    # InlineHilite extension: resolve custom formatter functions
    inlinehilite = config["mdx_configs"].get("pymdownx.inlinehilite", {})
    for inline in inlinehilite.get("custom_inline", []):
        if isinstance(inline.get("format"), str):
            inline["format"] = _resolve(inline.get("format"))
        elif isinstance(inline.get("format"), dict):
            object = inline["format"]["object"]
            inline["format"] = _resolve(object)(
                **inline["format"].get("kwds", {})
            )


def _resolve_pymdownx_tabbed(config: dict[str, Any]) -> None:
    # Tabbed extension: resolve slugification function
    tabbed = config["mdx_configs"].get("pymdownx.tabbed", {})
    if isinstance(tabbed.get("slugify"), dict):
        object = tabbed["slugify"].get("object", "pymdownx.slugs.slugify")
        tabbed["slugify"] = _resolve(object)(
            **tabbed["slugify"].get("kwds", {})
        )


def _resolve_pymdownx_blocks_tab(config: dict[str, Any]) -> None:
    # Blocks-tab extension: resolve slugification function
    blocks_tab = config["mdx_configs"].get("pymdownx.blocks.tab", {})
    if isinstance(blocks_tab.get("slugify"), dict):
        object = blocks_tab["slugify"].get("object", "pymdownx.slugs.slugify")
        blocks_tab["slugify"] = _resolve(object)(
            **blocks_tab["slugify"].get("kwds", {})
        )


def _resolve_pymdownx_superfences(config: dict[str, Any]) -> None:
    # Superfences extension: resolve format and validator functions
    superfences = config["mdx_configs"].get("pymdownx.superfences", {})
    for fence in superfences.get("custom_fences", []):
        if isinstance(fence.get("format"), str):
            fence["format"] = _resolve(fence.get("format"))
        elif isinstance(fence.get("format"), dict):
            object = fence["format"].get(
                "object", "pymdownx.superfences.fence_code_format"
            )
            fence["format"] = _resolve(object)(
                **fence["format"].get("kwds", {})
            )
        if isinstance(fence.get("validator"), str):
            fence["validator"] = _resolve(fence.get("validator"))
        elif isinstance(fence.get("validator"), dict):
            object = fence["validator"].get("object")
            callable_object = (
                _resolve(object) if object else lambda *args, **kwargs: True
            )
            fence["validator"] = callable_object(
                **fence["validator"].get("kwds", {})
            )


def _resolve_toc(config: dict[str, Any]) -> None:
    # Table of contents extension: resolve slugification function
    toc = config["mdx_configs"]["toc"]
    if isinstance(toc.get("slugify"), dict):
        object = toc["slugify"].get("object", "pymdownx.slugs.slugify")
        toc["slugify"] = _resolve(object)(**toc["slugify"].get("kwds", {}))


# ----------------------------------------------------------------------------


def _shim_autorefs(config: dict[str, Any]) -> None:
    mkdocstrings_enabled = (
        MkdocstringsExtension.name in config["markdown_extensions"]
    )

    # An explicit extension setting takes precedence over either plugin.
    if AutorefsExtension.name in config["markdown_extensions"]:
        options = config["mdx_configs"].get(AutorefsExtension.name, {})
        if not options.get("enabled", True):
            config["markdown_extensions"].remove(AutorefsExtension.name)
            return
    elif "autorefs" in config["plugins"]:
        plugin = config["plugins"]["autorefs"]["config"]
        if not plugin.get("enabled", True):
            return
        config["markdown_extensions"].append(AutorefsExtension.name)
    elif mkdocstrings_enabled:
        config["markdown_extensions"].append(AutorefsExtension.name)

    if mkdocstrings_enabled:
        mkdocstrings = config["mdx_configs"].get(MkdocstringsExtension.name, {})
        config["mdx_configs"].setdefault(AutorefsExtension.name, {})[
            "record_backlinks"
        ] = _python_handler_has_backlinks(mkdocstrings.get("handlers"))


def _shim_callouts(config: dict[str, Any]) -> None:
    """Enable callout blockquotes for an enabled callouts plugin."""
    if "callouts" not in config["plugins"]:
        return

    plugin = config["plugins"]["callouts"]["config"]
    if not plugin.get("enabled", True):
        return

    extension = "pymdownx.quotes"
    if extension not in config["markdown_extensions"]:
        config["markdown_extensions"].append(extension)
    config["mdx_configs"].setdefault(extension, {})["callouts"] = True


def _shim_gh_admonitions(config: dict[str, Any]) -> None:
    """Enable callout blockquotes for an enabled gh-admonitions plugin."""
    if "gh-admonitions" not in config["plugins"]:
        return

    plugin = config["plugins"]["gh-admonitions"]["config"]
    if not plugin.get("enabled", True):
        return

    extension = "pymdownx.quotes"
    if extension not in config["markdown_extensions"]:
        config["markdown_extensions"].append(extension)
    config["mdx_configs"].setdefault(extension, {})["callouts"] = True


def _shim_markdown_exec(config: dict[str, Any]) -> None:
    # Map markdown-exec plugin configuration to superfences configuration
    if "markdown-exec" in config["plugins"]:
        try:
            import markdown_exec  # noqa: PLC0415  # ty:ignore[unresolved-import]
        except ImportError as error:
            raise ConfigurationError(
                "markdown-exec plugin is enabled, but markdown-exec is not "
                "installed. Please install markdown-exec or disable the plugin."
            ) from error
        markdown_exec_config = config["plugins"]["markdown-exec"]["config"]
        enabled = markdown_exec_config.pop("enabled", True)
        languages = markdown_exec_config.get("languages", None)
        if enabled and (languages or languages is None):
            # Check ANSI colors requirement and pygments-ansi-color presence.
            trueish = ("auto", "required", True)
            ansi = markdown_exec_config.get("ansi", False) in trueish
            if ansi and not find_spec("pygments_ansi_color"):
                raise ConfigurationError(
                    "ANSI colors are required, but pygments-ansi-color is not "
                    "installed. Please install pygments-ansi-color or turn off "
                    "ANSI requirement in markdown-exec configuration."
                )
            # Update superfences configuration.
            if "pymdownx.superfences" not in config["markdown_extensions"]:
                config["markdown_extensions"].append("pymdownx.superfences")
            if "pymdownx.superfences" not in config["mdx_configs"]:
                config["mdx_configs"]["pymdownx.superfences"] = {}
            superfences = config["mdx_configs"]["pymdownx.superfences"]
            if "custom_fences" not in superfences:
                superfences["custom_fences"] = []
            superfences["custom_fences"].extend(
                _get_markdown_exec_superfences(languages)
            )
        # Save configuration in markdown-exec.
        # We must pass the original, mutable references,
        # since other shims and our `render` function might modify them.
        markdown_exec.markdown_config.save(
            config["markdown_extensions"],
            config["mdx_configs"],
        )


def _shim_mkdocstrings(config: dict[str, Any]) -> None:
    # The Markdown extension is already enabled
    if MkdocstringsExtension.name in config["markdown_extensions"]:
        options = config["mdx_configs"].get(MkdocstringsExtension.name, {})
        if not options.get("enabled", True):
            config["markdown_extensions"].remove(MkdocstringsExtension.name)
        return
    # Map mkdocstrings plugin configuration to the extension configuration
    if "mkdocstrings" in config["plugins"]:
        plugin = config["plugins"]["mkdocstrings"]["config"]
        if plugin.get("enabled", True):
            if not find_spec("mkdocstrings"):
                raise ConfigurationError(
                    "mkdocstrings plugin is enabled, but mkdocstrings is not "
                    "installed. Please install mkdocstrings or disable the "
                    "plugin."
                )
            config["markdown_extensions"].append(MkdocstringsExtension.name)
            config["mdx_configs"][MkdocstringsExtension.name] = plugin


def _shim_glightbox(config: dict[str, Any]) -> None:
    # The Markdown extension is already enabled
    if GlightboxExtension.name in config["markdown_extensions"]:
        return
    # Map glightbox plugin configuration to the extension configuration
    if "glightbox" in config["plugins"]:
        plugin = config["plugins"]["glightbox"]["config"]
        if plugin.get("enabled", True):
            config["markdown_extensions"].append(GlightboxExtension.name)
            config["mdx_configs"][GlightboxExtension.name] = plugin


def _shim_media(config: dict[str, Any]) -> None:
    """Map the audio and video plugins onto one Markdown extension."""
    plugins = config["plugins"]
    present = any(name in plugins for name in ("mkdocs-video", "mkdocs-audio"))
    if not present:
        return

    name = MediaExtension.name
    direct = name in config["markdown_extensions"]
    if not direct:
        config["markdown_extensions"].append(name)
    media = config["mdx_configs"].setdefault(name, {})
    if "mkdocs-video" in plugins and "mkdocs-audio" in plugins:
        media.setdefault(
            "order",
            [
                "video" if plugin_name == "mkdocs-video" else "audio"
                for plugin_name in plugins
                if plugin_name in {"mkdocs-video", "mkdocs-audio"}
            ],
        )

    for kind, plugin_name in (
        ("video", "mkdocs-video"),
        ("audio", "mkdocs-audio"),
    ):
        settings = media.setdefault(kind, {})
        if plugin_name in plugins:
            for option, value in plugins[plugin_name]["config"].items():
                settings.setdefault(option, value)
        if not direct:
            settings.setdefault("enabled", plugin_name in plugins)


def _shim_macros(config: dict[str, Any]) -> None:
    # The Markdown extension is already enabled
    if MacrosExtension.name in config["markdown_extensions"]:
        return
    # Map macros plugin configuration to the extension configuration
    if "macros" in config["plugins"]:
        plugin = config["plugins"]["macros"]["config"]
        if plugin.get("enabled", True):
            config["markdown_extensions"].append(MacrosExtension.name)
            config["mdx_configs"][MacrosExtension.name] = plugin


def _shim_markdownextradata(config: dict[str, Any]) -> None:
    """Map markdownextradata configuration to its compatibility extension."""
    name = MarkdownExtraDataExtension.name
    if name not in config["markdown_extensions"]:
        plugin = config["plugins"].get("markdownextradata", {}).get("config")
        if plugin is None or not plugin.get("enabled", True):
            return
        config["markdown_extensions"].append(name)
        config["mdx_configs"][name] = plugin

    options = config["mdx_configs"].get(name, {})
    if options.get("enabled", True):
        # External data is also made available to theme templates and macros.
        config["extra"] = load_extra_data(
            config, options.get("data"), for_templates=True
        )


def _shim_table_reader(config: dict[str, Any]) -> None:
    """Map table-reader configuration to its compatibility extension."""
    if "table-reader" not in config["plugins"]:
        return

    plugin = config["plugins"]["table-reader"]["config"]
    if not plugin.get("enabled", True):
        return

    # With macros enabled, the shared readers are added directly to its Jinja
    # environment, matching the integration behavior of the MkDocs plugins.
    macros_config = config["mdx_configs"].get(MacrosExtension.name, {})
    macros_enabled = MacrosExtension.name in config[
        "markdown_extensions"
    ] and macros_config.get("enabled", True)
    if (
        macros_enabled
        or TableReaderExtension.name in config["markdown_extensions"]
    ):
        return

    config["markdown_extensions"].append(TableReaderExtension.name)
    config["mdx_configs"][TableReaderExtension.name] = plugin


# ----------------------------------------------------------------------------


def _shim_include_markdown(config: dict[str, Any]) -> None:
    """Map include-markdown 7.3.0 configuration to Snippets."""
    name = IncludeMarkdownExtension.name
    extensions = config["markdown_extensions"]
    if name not in extensions:
        plugin = config["plugins"].get("include-markdown", {}).get("config")
        if plugin is None or not plugin.get("enabled", True):
            return
        extensions.append(name)
        config["mdx_configs"][name] = plugin

    options = config["mdx_configs"].get(name, {})
    if not options.get("enabled", True):
        return

    # Direct extension options are validated before the Rust detector is built.
    try:
        IncludeMarkdownConfig(
            **{key: value for key, value in options.items() if key != "enabled"}
        )
    except (TypeError, ValueError) as error:
        raise ConfigurationError(str(error)) from error

    snippets = "pymdownx.snippets"
    if snippets not in extensions:
        extensions.append(snippets)
    settings = config["mdx_configs"].setdefault(snippets, {})
    defaults = {
        "base_path": [str(Path(config["root_dir"]) / config["docs_dir"])],
        "restrict_base_path": False,
        "check_paths": True,
        "encoding": options.get("encoding", "utf-8"),
        "url_download": options.get("include_from_url", True),
        "dedent_subsections": options.get("dedent", False),
    }
    for key, value in defaults.items():
        settings.setdefault(key, value)

    # The adapter is registered after Snippets so its configuration is reused.
    extensions.remove(name)
    extensions.append(name)


def _ignore_directory(dirpath: str) -> bool:
    """Determine whether to ignore a folder based on its name."""
    return dirpath == "__pycache__" or dirpath.startswith(".venv")


def _get_markdown_exec_superfences(
    languages: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Get superfences configuration for markdown-exec."""
    import markdown_exec  # noqa: PLC0415  # ty:ignore[unresolved-import]

    return [
        {
            "name": language,
            "class": language,
            "validator": markdown_exec.validator,
            "format": markdown_exec.formatter,
        }
        for language in languages or markdown_exec.formatters.keys()
    ]


def _list_py_modules(path: Path) -> Iterator[Path]:
    """List Python modules in a directory, recursively."""
    for root, dirs, files in os.walk(path, topdown=True, followlinks=True):
        dirs[:] = [dir for dir in dirs if not _ignore_directory(dir)]
        for relfile in files:
            if os.path.splitext(relfile)[1] in {
                ".py",
                ".pyc",
                ".pyo",
                ".pyd",
                ".pyi",
                ".so",
            }:
                yield Path(root, relfile)


def _list_sources(config: dict, config_file: str) -> set[tuple[str, int]]:
    """List all absolute links to source files for mkdocstrings."""
    python_paths = (
        config["plugins"]
        .get("mkdocstrings", {})
        .get("config", {})
        .get("handlers", {})
        .get("python", {})
        .get("paths", ())
    )
    files_with_hash = set()
    root = Path(config_file).parent.resolve()
    for python_path in python_paths:
        path = root.joinpath(python_path).resolve()
        if path.is_dir() and path.is_relative_to(root) and path != root:
            for py_module in _list_py_modules(path):
                files_with_hash.add(
                    (str(py_module), int(os.path.getmtime(py_module)))
                )
    return files_with_hash


def _list_snippet_files(config: dict, config_file: str) -> set[tuple[str, int]]:
    """List files referenced in pymdownx.snippets auto_append configuration."""
    snippets_config = config["mdx_configs"].get("pymdownx.snippets", {})
    auto_append = snippets_config.get("auto_append", [])
    base_paths = snippets_config.get("base_path", ["."])

    root = Path(config_file).parent.resolve()
    files_with_mtime = set()
    for file_name in auto_append:
        for base_path in base_paths:
            candidate = root.joinpath(base_path, file_name).resolve()
            if candidate.is_file():
                mtime = int(os.path.getmtime(candidate))
                files_with_mtime.add((str(candidate), mtime))
                break

    return files_with_mtime


def _list_macros_files(config: dict, config_file: str) -> set[tuple[str, int]]:
    """List files referenced in macros plugin/extension."""
    root = Path(config_file).parent.resolve()
    macros_config = config["mdx_configs"].get(MacrosExtension.name, {})
    if MacrosExtension.name not in config[
        "markdown_extensions"
    ] or not macros_config.get("enabled", True):
        return set()
    macros_files = []
    files_with_mtime = set()

    module = macros_config.get("module_name", "main")
    if (module_path := root.joinpath(module + ".py").resolve()).is_file():
        macros_files.append(module_path)

    pluglets = macros_config.get("modules", [])
    for pluglet in pluglets:
        pluglet_module = importlib.import_module(pluglet)
        if pluglet_module.__file__:
            macros_files.append(pluglet_module.__file__)

    include_yaml: list[str] | dict[str, str] = macros_config.get(
        "include_yaml", []
    )
    if isinstance(include_yaml, dict):
        include_yaml = list(include_yaml.values())
    for yaml_file in include_yaml:
        candidate = root.joinpath(yaml_file).resolve()
        if candidate.is_file():
            macros_files.append(candidate)

    for file_path in macros_files:
        mtime = int(os.path.getmtime(file_path))
        files_with_mtime.add((str(file_path), mtime))

    include_dir = macros_config.get("include_dir") or config["docs_dir"]
    if include_dir:
        candidate_dir = root.joinpath(include_dir).resolve()
        if candidate_dir.is_dir():
            for root, _, files in os.walk(candidate_dir):
                for file in files:
                    file_path = os.path.join(root, file)
                    if not os.path.isfile(file_path):
                        continue
                    mtime = int(os.path.getmtime(file_path))
                    files_with_mtime.add((file_path, mtime))

    return files_with_mtime


def _list_markdownextradata_files(config: dict) -> set[tuple[str, int]]:
    """List files referenced in markdownextradata plugin/extension."""
    name = MarkdownExtraDataExtension.name
    options = config["mdx_configs"].get(name, {})
    if name not in config["markdown_extensions"] or not options.get(
        "enabled", True
    ):
        return set()
    return {
        (str(path), int(path.stat().st_mtime))
        for path, _ in iter_data_files(config, options.get("data"))
    }


def _list_llmstxt_files(config: dict) -> set[tuple[str, int]]:
    """Track the preproces script's contents for watch and cache."""
    settings = config["plugins"]["llmstxt"]["config"]
    if not settings["enabled"] or settings["preprocess"] is None:
        return set()
    path = Path(settings["preprocess"])
    return {(str(path), _hash(path.read_bytes()))}


def _list_watch_files(config: dict, config_file: str) -> set[tuple[str, int]]:
    """List files for user-defined watch paths."""
    root = Path(config_file).parent.resolve()
    files_with_mtime: set[tuple[str, int]] = set()
    for watch_path in config.get("watch", []):
        path = root.joinpath(watch_path).resolve()
        if path.is_file():
            mtime = int(os.path.getmtime(path))
            files_with_mtime.add((str(path), mtime))
        elif path.is_dir():
            for dirpath, _, files in os.walk(path):
                for file in files:
                    file_path = os.path.join(dirpath, file)
                    if not os.path.isfile(file_path):
                        continue
                    mtime = int(os.path.getmtime(file_path))
                    files_with_mtime.add((file_path, mtime))
    return files_with_mtime


def _list_templates(config: dict) -> list[tuple[str, int]]:
    """List all template files in the theme directories."""
    # Collect file paths and their mtimes
    files_with_mtime = []
    for directory in config["theme_dirs"]:
        for root, _, files in os.walk(directory):
            if ".icons" in root:
                continue
            for file in files:
                file_path = os.path.join(root, file)
                # Subsecond edits must be reflected in the template cache key.
                mtime = os.stat(file_path).st_mtime_ns
                files_with_mtime.append((file_path, mtime))

    # Sort by file path for deterministic order
    return sorted(files_with_mtime)


# -----------------------------------------------------------------------------
# Note: we do a lot of validation on configuration settings in the following
# helpers (presence, shape, type, value). This is transitional: configuration
# parsing and validation will move to Rust at some point. Doing this in Python
# is an easy win until we start working on configuration in Rust.


def _is_index(path: str) -> bool:
    """Returns, whether the given path points to a section index."""
    return os.path.basename(path) in ("index.md", "README.md")


def _convert_nav(nav: list) -> list:
    """Convert MkDocs navigation."""
    return [_convert_nav_item(entry) for entry in nav]


def _convert_nav_item(item: str | dict | list) -> dict | list:
    """Convert MkDocs shorthand navigation structure into something manageable.

    We need to annotate each item with a title, URL, icon, and children.
    """
    if isinstance(item, str):
        return {
            "title": None,
            "url": item,
            "canonical_url": None,
            "meta": None,
            "children": [],
            "is_index": _is_index(item),
            "active": False,
        }

    # Handle Title: URL
    if isinstance(item, dict):
        for title, value in item.items():
            if isinstance(value, str):
                return {
                    "title": str(title),
                    "url": value.strip(),
                    "canonical_url": None,
                    "meta": None,
                    "children": [],
                    "is_index": _is_index(value.strip()),
                    "active": False,
                }
            if isinstance(value, list):
                return {
                    "title": str(title),
                    "url": None,
                    "canonical_url": None,
                    "meta": None,
                    "children": [_convert_nav_item(child) for child in value],
                    "is_index": False,
                    "active": False,
                }
            raise ConfigurationError(
                f"Unknown nav item value type: {type(value)}"
            )

    # Handle a list of items
    elif isinstance(item, list):
        return [_convert_nav_item(child) for child in item]

    raise ConfigurationError(f"Unknown nav item type: {type(item)}")


def _convert_extra(data: dict | list) -> dict | list:
    """Recursively convert None values in a dictionary/list to empty strings."""
    if isinstance(data, dict):
        # Process each key-value pair in the dictionary
        return {
            key: _convert_extra(value)
            if isinstance(value, (dict, list))
            else ("" if value is None else value)
            for key, value in data.items()
        }
    if isinstance(data, list):
        # Process each item in the list
        return [
            _convert_extra(item)
            if isinstance(item, (dict, list))
            else ("" if item is None else item)
            for item in data
        ]
    return data


def _convert_extra_javascript(
    value: list, *, infer_polyfill_modules: bool = False
) -> list:
    """Ensure extra_javascript uses a structured format."""
    for i, item in enumerate(value):
        if isinstance(item, str):
            # Module inference is applied only to lowercase string endings.
            value[i] = {
                "path": item,
                "type": (
                    "module"
                    if item.endswith(".mjs") and not infer_polyfill_modules
                    else None
                ),
                "async": False,
                "defer": False,
            }
        elif isinstance(item, dict):
            item.setdefault("path", "")
            item.setdefault("type", None)
            item.setdefault("async", False)
            item.setdefault("defer", False)
        else:
            raise ConfigurationError(
                f"Unknown extra_javascript item type: {type(item)}"
            )

    # Legacy module inference is retained for polyfills, which share the filter.
    if infer_polyfill_modules:
        for item in value:
            if (
                item["type"] is None
                and Path(item["path"]).suffix.lower() == ".mjs"
            ):
                item["type"] = "module"

    # Return resulting value
    return value


def _convert_markdown_extensions(
    value: Any,
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Convert Markdown extensions to what Python Markdown expects."""
    # Explicit extension order is preserved; fallback fences are added below.
    markdown_extensions = ["toc", "tables"]
    mdx_configs: dict[str, dict[str, Any]] = {
        ext: {} for ext in markdown_extensions
    }

    if value is None:
        value = []
    if not isinstance(value, (dict, list)):
        raise ConfigurationError(
            "Markdown extensions must be a list or mapping"
        )

    # In case of Python Markdown Extensions, we allow to omit the necessary
    # quotes around the extension names, so we need to hoist the extensions
    # configuration one level up. This is a pre-processing step before we
    # actually parse the configuration.
    if isinstance(value, dict):
        value = dict(value)

    if isinstance(value, dict) and "pymdownx" in value:
        pymdownx = value.pop("pymdownx")
        if not isinstance(pymdownx, dict):
            raise ConfigurationError(
                "pymdownx Markdown extensions must be a mapping"
            )
        for ext, conf in pymdownx.items():
            if not isinstance(ext, str):
                raise ConfigurationError(
                    "Markdown extension names must be strings"
                )
            # Special case for blocks extension, which has another level of
            # nesting. This is the only extension that requires this.
            if ext == "blocks":
                if not isinstance(conf, dict):
                    raise ConfigurationError(
                        "pymdownx.blocks Markdown extensions must be a mapping"
                    )
                for block, config in conf.items():
                    if not isinstance(block, str):
                        raise ConfigurationError(
                            "Markdown extension names must be strings"
                        )
                    value[f"pymdownx.{ext}.{block}"] = config
            else:
                value[f"pymdownx.{ext}"] = conf

    # Same as for Python Markdown extensions, see above
    if isinstance(value, dict) and "zensical" in value:
        zensical = value.pop("zensical")
        if not isinstance(zensical, dict):
            raise ConfigurationError(
                "zensical Markdown extensions must be a mapping"
            )
        for ext, conf in zensical.items():
            if not isinstance(ext, str):
                raise ConfigurationError(
                    "Markdown extension names must be strings"
                )
            if ext == "extensions":
                if not isinstance(conf, dict):
                    raise ConfigurationError(
                        "zensical.extensions Markdown extensions must be a "
                        "mapping"
                    )
                for key, config in conf.items():
                    if not isinstance(key, str):
                        raise ConfigurationError(
                            "Markdown extension names must be strings"
                        )
                    value[f"zensical.{ext}.{key}"] = config
            else:
                value[f"zensical.{ext}"] = conf

    extensions, configs = _convert_plugin_markdown_extensions(value)

    # An explicit SuperFences entry is retained at its configured position.
    # The fallback is added last to prevent replacement by extra.
    if "pymdownx.superfences" not in extensions:
        extensions.append("pymdownx.superfences")
        configs.setdefault("pymdownx.superfences", {})

    markdown_extensions.extend(extensions)
    mdx_configs.update(configs)

    # Return extension list and configuration, after ensuring they're unique
    seen = set()
    mdx_exts = [
        ext
        for ext in markdown_extensions
        if not (ext in seen or seen.add(ext))  # ty:ignore[redundant-condition]
    ]
    return mdx_exts, mdx_configs


def _convert_plugin_markdown_extensions(
    value: Any,
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Normalize a plugin-local Python-Markdown configuration.

    Unlike the site renderer, plugin-local Markdown parsers do not inherit
    Zensical's default extensions. This mirrors MkDocs' MarkdownExtensions
    configuration option while retaining extension names and configuration in
    Python, where callable values remain usable.
    """
    markdown_extensions: list[str] = []
    mdx_configs: dict[str, dict[str, Any]] = {}

    def add(extension: Any, extension_config: Any) -> None:
        if not isinstance(extension, str):
            raise ConfigurationError("Markdown extension names must be strings")
        extension = _extension_alias(extension)
        if not extension_config:
            extension_config = {}
        if not isinstance(extension_config, dict):
            raise ConfigurationError(
                "Markdown extension configurations must be mappings"
            )
        markdown_extensions.append(extension)
        mdx_configs[extension] = cast("dict[str, Any]", extension_config)

    if value is None:
        return markdown_extensions, mdx_configs
    if not isinstance(value, (dict, list)):
        raise ConfigurationError(
            "Plugin Markdown extensions must be a list or mapping"
        )

    if isinstance(value, dict):
        for extension, extension_config in value.items():
            add(extension, extension_config)
    else:
        for item in value:
            if isinstance(item, str):
                add(item, {})
                continue
            if not isinstance(item, dict):
                raise ConfigurationError(
                    "Markdown extensions must be strings or mappings"
                )
            if len(item) != 1:
                raise ConfigurationError(
                    "Markdown extension mappings must contain one entry"
                )
            extension, extension_config = next(iter(item.items()))
            add(extension, extension_config)
    return markdown_extensions, mdx_configs


def _reject_unknown_options(
    label: str, plugin: dict[str, Any], supported: set[str]
) -> None:
    """Reject unknown options in a supported plugin configuration."""
    for name in plugin:
        if not isinstance(name, str):
            raise ConfigurationError(f"{label} option names must be strings")
    if unknown := set(plugin) - supported:
        name = min(unknown)
        raise ConfigurationError(f"unknown {label} option: {name}")


def _validate_boolean_options(
    label: str, plugin: dict[str, Any], options: Iterable[str]
) -> None:
    """Validate boolean options in a supported plugin configuration."""
    for name in options:
        if name in plugin and not isinstance(plugin[name], bool):
            raise ConfigurationError(f"{label} {name} must be a boolean")


def _validate_string_options(
    label: str, plugin: dict[str, Any], options: Iterable[str]
) -> None:
    """Validate string options in a supported plugin configuration."""
    for name in options:
        if name in plugin and not isinstance(plugin[name], str):
            raise ConfigurationError(f"{label} {name} must be a string")


def _normalize_llmstxt(
    raw: dict[str, Any], config: dict, present: bool
) -> dict[str, Any]:
    """Validate LLM text output settings and preserve section order."""
    defaults: dict[str, Any] = {
        "enabled": present,
        "autoclean": True,
        "base_url": None,
        "markdown_description": None,
        "full_output": None,
        "preprocess": None,
        "sections": {},
    }
    _reject_unknown_options("llmstxt", raw, set(defaults))
    settings = {**defaults, **raw}
    _validate_boolean_options("llmstxt", settings, ("enabled", "autoclean"))
    for name in ("base_url", "markdown_description", "full_output"):
        if settings[name] is not None and not isinstance(settings[name], str):
            raise ConfigurationError(f"llmstxt {name} must be a string or null")
    if settings["enabled"] and not config.get("site_url"):
        raise ConfigurationError("llmstxt requires site_url")
    if settings["preprocess"] is not None:
        script = settings["preprocess"]
        if not isinstance(script, str) or not script:
            raise ConfigurationError(
                "llmstxt preprocess must be a non-empty script path or null"
            )
        script_path = Path(config["root_dir"], script).resolve()
        if settings["enabled"] and not script_path.is_file():
            raise ConfigurationError(
                f"llmstxt preprocess script not found: {script_path}"
            )
        settings["preprocess"] = str(script_path)
    if settings["full_output"] is not None:
        filename = settings["full_output"]
        invalid_character = any(
            character in filename for character in ("\\", "\0", ":")
        )
        invalid_component = any(
            part in ("", ".", "..") for part in filename.split("/")
        )
        if invalid_character or invalid_component:
            raise ConfigurationError(
                "llmstxt `full_output` must be a relative file path "
                "within site_dir"
            )
        if filename == "llms.txt":
            raise ConfigurationError(
                "llmstxt full_output must differ from llms.txt"
            )
    if not isinstance(settings["sections"], dict):
        raise ConfigurationError("llmstxt sections must be a mapping")
    sections = []
    for title, entries in settings["sections"].items():
        if not isinstance(title, str) or not isinstance(entries, list):
            raise ConfigurationError(
                "llmstxt sections must map strings to lists"
            )
        inputs = []
        for entry in entries:
            if isinstance(entry, str):
                pattern, description = entry, ""
            elif isinstance(entry, dict) and len(entry) == 1:
                pattern, description = next(iter(entry.items()))
            else:
                raise ConfigurationError(
                    "llmstxt section entries must be paths "
                    "or single-entry mappings"
                )
            if (
                not isinstance(pattern, str)
                or not pattern
                or not isinstance(description, str)
            ):
                raise ConfigurationError(
                    "llmstxt paths must be non-empty strings and descriptions "
                    "must be strings"
                )
            expression = None
            if "*" in pattern:
                # Python uses match(); Rust needs an explicit start anchor.
                expression = r"\A" + fnmatch.translate(pattern)
                # Rust does not need Python's backtracking optimization.
                expression = expression.replace("(?>", "(?:").replace(
                    r"\Z", r"\z"
                )
            inputs.append(
                {
                    "pattern": pattern,
                    "description": description,
                    "expression": expression,
                }
            )
        sections.append({"title": title, "inputs": inputs})
    settings["sections"] = sections
    return settings


def _normalize_rss(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate and fill the MkDocs RSS plugin's supported settings."""
    rss = dict(raw)
    defaults: dict[str, Any] = {
        "enabled": True,
        "abstract_chars_count": 160,
        "abstract_delimiter": "<!-- more -->",
        "categories": [],
        "comments_path": None,
        "feed_description": None,
        "feed_title": None,
        "feed_ttl": 1440,
        "image": None,
        "json_feed_enabled": True,
        "length": 20,
        "match_path": ".*",
        "pretty_print": False,
        "rss_feed_enabled": True,
        "stylesheet": "auto",
        "url_parameters": {},
        "use_git": True,
        "use_material_blog": True,
        "use_material_social_cards": True,
    }
    _reject_unknown_options(
        "rss",
        rss,
        set(defaults) | {"cache_dir", "date_from_meta", "feeds_filenames"},
    )
    # Upstream only uses cache_dir for remote image requests. Feed generation
    # does not make network requests, so the setting has no native effect.
    cache_dir = rss.pop("cache_dir", None)
    if cache_dir is not None and not isinstance(cache_dir, str):
        raise ConfigurationError("rss cache_dir must be a string")
    for name, value in defaults.items():
        rss.setdefault(name, value)
    _validate_boolean_options(
        "rss",
        rss,
        (
            "enabled",
            "json_feed_enabled",
            "pretty_print",
            "rss_feed_enabled",
            "use_git",
            "use_material_blog",
            "use_material_social_cards",
        ),
    )
    _validate_string_options(
        "rss", rss, ("abstract_delimiter", "match_path", "stylesheet")
    )
    for name in ("comments_path", "feed_description", "feed_title", "image"):
        if rss[name] is not None and not isinstance(rss[name], str):
            raise ConfigurationError(f"rss {name} must be a string")
    for name in ("abstract_chars_count", "feed_ttl", "length"):
        if isinstance(rss[name], bool) or not isinstance(rss[name], int):
            raise ConfigurationError(f"rss {name} must be an integer")
    if (
        rss["abstract_chars_count"] < -1
        or rss["feed_ttl"] < 0
        or rss["length"] < 0
    ):
        raise ConfigurationError(
            "rss abstract_chars_count must be at least -1; "
            "feed_ttl and length must be non-negative"
        )
    if not isinstance(rss["categories"], list) or not all(
        isinstance(value, str) for value in rss["categories"]
    ):
        raise ConfigurationError("rss categories must be a list of strings")
    if not isinstance(rss["url_parameters"], dict) or not all(
        isinstance(key, str) and isinstance(value, (str, int, float, bool))
        for key, value in rss["url_parameters"].items()
    ):
        raise ConfigurationError(
            "rss url_parameters must be a mapping of scalar values"
        )
    rss["url_parameters"] = [
        (key, str(value)) for key, value in rss["url_parameters"].items()
    ]
    try:
        re.compile(rss["match_path"])
    except re.error as error:
        raise ConfigurationError(f"invalid rss match_path: {error}") from error
    dates = rss.get("date_from_meta") or {}
    if not isinstance(dates, dict):
        raise ConfigurationError("rss date_from_meta must be a mapping")
    date_defaults = {
        "as_creation": "git",
        "as_update": "git",
        "datetime_format": "%Y-%m-%d %H:%M",
        "default_time": "00:00",
        "default_timezone": "UTC",
    }
    _reject_unknown_options("rss date_from_meta", dates, set(date_defaults))
    rss["date_from_meta"] = {**date_defaults, **dates}
    for name in ("as_creation", "as_update"):
        if isinstance(rss["date_from_meta"][name], bool):
            rss["date_from_meta"][name] = "git"
    _validate_string_options(
        "rss date_from_meta", rss["date_from_meta"], date_defaults
    )
    try:
        datetime.strptime(  # noqa: DTZ007 - validates only a clock time
            rss["date_from_meta"]["default_time"], "%H:%M"
        )
    except ValueError as error:
        raise ConfigurationError(
            f"invalid rss date_from_meta: {error}"
        ) from error
    try:
        _validate_timezone(rss["date_from_meta"]["default_timezone"])
    except ValueError as error:
        raise ConfigurationError(
            f"invalid rss date_from_meta.default_timezone: {error}"
        ) from error
    filenames = rss.get("feeds_filenames") or {}
    if not isinstance(filenames, dict):
        raise ConfigurationError("rss feeds_filenames must be a mapping")
    filename_defaults = {
        "json_created": "feed_json_created.json",
        "json_updated": "feed_json_updated.json",
        "rss_created": "feed_rss_created.xml",
        "rss_updated": "feed_rss_updated.xml",
    }
    _reject_unknown_options(
        "rss feeds_filenames", filenames, set(filename_defaults)
    )
    rss["feeds_filenames"] = {**filename_defaults, **filenames}
    _validate_string_options(
        "rss feeds_filenames", rss["feeds_filenames"], filename_defaults
    )
    for filename in rss["feeds_filenames"].values():
        if (
            not filename
            or filename.startswith("/")
            or any(part in ("", ".", "..") for part in filename.split("/"))
        ):
            raise ConfigurationError(f"invalid rss feed filename: {filename}")
    # Accept the upstream option until native social metadata is available.
    rss.pop("use_material_social_cards")
    return rss


def _validate_string_list(label: str, plugin: dict, name: str) -> None:
    """Validate a list of paths or patterns without coercing its entries."""
    value = plugin[name]
    if not isinstance(value, list) or not all(
        isinstance(item, str) for item in value
    ):
        raise ConfigurationError(f"{label} {name} must be a list of strings")


def _validate_api_root(label: str, plugin: dict, name: str) -> None:
    """Keep generated documentation within its documentation source root."""
    value = plugin[name].replace("\\", "/").rstrip("/")
    if (
        not value
        or value.startswith("/")
        or any(
            part in {"", ".", ".."} or ":" in part for part in value.split("/")
        )
    ):
        raise ConfigurationError(
            f"{label} {name} must be a relative directory path"
        )
    plugin[name] = value


def _normalize_optimize(value: dict[str, Any], name: str) -> dict[str, Any]:
    """Validate Material optimize options and fill their defaults."""
    defaults = {
        "enabled": True,
        "concurrency": max(1, (os.cpu_count() or 1) - 1),
        "cache": True,
        "cache_dir": ".cache/plugin/optimize",
        "optimize": True,
        "optimize_png": True,
        "optimize_png_speed": 3,
        "optimize_png_strip": True,
        "optimize_jpg": True,
        "optimize_jpg_quality": 60,
        "optimize_jpg_progressive": True,
        "optimize_include": [],
        "optimize_exclude": [],
        "print_gain": True,
        "print_gain_summary": True,
    }
    _reject_unknown_options(name, value, set(defaults))
    for option, default in defaults.items():
        value.setdefault(option, default)
    _validate_boolean_options(
        name,
        value,
        [
            option
            for option, default in defaults.items()
            if isinstance(default, bool)
        ],
    )
    _validate_string_options(name, value, ("cache_dir",))
    for option, minimum, maximum in (
        ("concurrency", 1, None),
        ("optimize_png_speed", 1, 10),
        ("optimize_jpg_quality", 0, 100),
    ):
        number = value[option]
        if (
            type(number) is not int
            or number < minimum
            or (maximum is not None and number > maximum)
        ):
            bounds = (
                f"between {minimum} and {maximum}"
                if maximum is not None
                else "greater than zero"
            )
            raise ConfigurationError(
                f"{name} {option} must be an integer {bounds}"
            )
    for option in ("optimize_include", "optimize_exclude"):
        _validate_string_list(name, value, option)
    return value


def _normalize_privacy(value: dict[str, Any], name: str) -> dict[str, Any]:
    """Validate Material privacy options and fill their defaults."""
    aliases = {
        "external_assets": "assets_fetch",
        "external_assets_dir": "assets_fetch_dir",
        "external_assets_include": "assets_include",
        "external_assets_exclude": "assets_exclude",
        "external_assets_expr": "assets_expr_map",
        "external_links": "links",
        "external_links_attr_map": "links_attr_map",
        "external_links_noopener": "links_noopener",
    }
    for old, new in aliases.items():
        if old in value:
            warnings.warn(
                f"{name} {old} is deprecated; use {new}",
                DeprecationWarning,
                stacklevel=3,
            )
            value.setdefault(new, value.pop(old))

    defaults = {
        "enabled": True,
        "concurrency": max(1, (os.cpu_count() or 1) - 1),
        "cache": True,
        "cache_dir": ".cache/plugin/privacy",
        "log": True,
        "log_level": "info",
        "assets": True,
        "assets_fetch": True,
        "assets_fetch_dir": "assets/external",
        "assets_include": [],
        "assets_exclude": [],
        "assets_expr_map": {},
        "links": True,
        "links_attr_map": {},
        "links_noopener": True,
    }
    _reject_unknown_options(name, value, set(defaults))
    for option, default in defaults.items():
        value.setdefault(option, default)
    _validate_boolean_options(
        name,
        value,
        (
            "enabled",
            "cache",
            "log",
            "assets",
            "assets_fetch",
            "links",
            "links_noopener",
        ),
    )
    _validate_string_options(
        name, value, ("cache_dir", "log_level", "assets_fetch_dir")
    )
    if type(value["concurrency"]) is not int or value["concurrency"] < 1:
        raise ConfigurationError(
            f"{name} concurrency must be a positive integer"
        )
    if value["log_level"] not in {"error", "warn", "info", "debug"}:
        raise ConfigurationError(
            f"{name} log_level must be error, warn, info or debug"
        )
    directory = value["assets_fetch_dir"].replace("\\", "/").rstrip("/")
    if (
        not directory
        or directory.startswith("/")
        or re.match(r"^[A-Za-z]:", directory)
        or any(part in {"", ".", ".."} for part in directory.split("/"))
        or "\0" in directory
    ):
        raise ConfigurationError(
            f"{name} assets_fetch_dir must be a safe site-relative path"
        )
    value["assets_fetch_dir"] = directory
    for option in ("assets_include", "assets_exclude"):
        _validate_string_list(name, value, option)
    for option in ("assets_expr_map", "links_attr_map"):
        mapping = value[option]
        if not isinstance(mapping, dict) or any(
            not isinstance(key, str) or not isinstance(item, str)
            for key, item in mapping.items()
        ):
            raise ConfigurationError(
                f"{name} {option} must be a mapping of strings to strings"
            )
    for extension, expression in value["assets_expr_map"].items():
        try:
            pattern = re.compile(expression, re.IGNORECASE | re.MULTILINE)
        except re.error as error:
            raise ConfigurationError(
                f"{name} invalid assets_expr_map expression for "
                f"{extension}: {error}"
            ) from error
        if "url" not in pattern.groupindex:
            raise ConfigurationError(
                f"{name} assets_expr_map expressions must contain "
                "a named 'url' group"
            )
    for attribute in value["links_attr_map"]:
        if not attribute or any(
            character.isspace() or character in "\"'<>/=\0"
            for character in attribute
        ):
            raise ConfigurationError(
                f"{name} links_attr_map contains an invalid attribute name"
            )
    return value


def _validate_notebook_exporter_options(options: dict[str, Any]) -> None:
    """Validate exporter traits without constructing a notebook pipeline."""
    from nbconvert.exporters import HTMLExporter  # noqa: PLC0415
    from traitlets import Bool, HasTraits, Int, TraitError  # noqa: PLC0415

    managed = {
        "template_name",
        "template_file",
        "template_extension",
        "template_paths",
        "extra_template_paths",
        "extra_template_basedirs",
        "filters",
        "preprocessors",
        "default_preprocessors",
        "theme",
        "mathjax_url",
    }
    traits = HTMLExporter.class_traits(config=True)
    owner = HasTraits()
    for name, value in options.items():
        label = f"mkdocs-jupyter html_exporter_options.{name}"
        if name in managed:
            raise ConfigurationError(
                f"{label} is managed by the notebook pipeline; "
                "use the dedicated plugin settings"
            )
        if name not in traits:
            raise ConfigurationError(f"unknown {label}")
        trait = traits[name]
        # Numeric coercions accepted by Bool and Int traits are not useful
        # in configuration. Explicit values are required instead.
        if isinstance(trait, Bool) and type(value) is not bool:
            raise ConfigurationError(f"invalid {label}: expected a boolean")
        if isinstance(trait, Int) and type(value) is not int:
            raise ConfigurationError(f"invalid {label}: expected an integer")
        try:
            trait._validate(owner, value)
        except TraitError as error:
            raise ConfigurationError(f"invalid {label}: {error}") from error
    try:
        json.dumps(options, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ConfigurationError(
            "mkdocs-jupyter html_exporter_options must contain JSON values"
        ) from error


def _normalize_jupyter(
    value: dict[str, Any], *, root: str = "."
) -> dict[str, Any]:
    """Normalize the mkdocs-jupyter options without importing the plugin."""
    defaults: dict[str, Any] = {
        "enabled": True,
        "include": ["*.py", "*.ipynb", "*.md"],
        "ignore": [],
        "execute": False,
        "execute_ignore": [],
        "markdown_cell_processor": "jupyter",
        "theme": "",
        "dark_scheme": "slate",
        "dark_selector": None,
        "kernel_name": "",
        "include_source": False,
        "ignore_h1_titles": False,
        "allow_errors": True,
        "show_input": True,
        "no_input": False,
        "no_prompt": False,
        "remove_tag_config": {},
        "highlight_extra_classes": "",
        "include_requirejs": False,
        "toc_depth": 6,
        "data_files": {},
        "mathjax_version": 4,
        "custom_mathjax_url": "",
        "custom_template": None,
        "html_exporter_options": {},
        "cache": True,
        "cache_dir": ".cache/mkdocs-jupyter",
    }
    _reject_unknown_options("mkdocs-jupyter", value, set(defaults))
    value = {**defaults, **value}
    exporter_options = value["html_exporter_options"]
    if not isinstance(exporter_options, dict) or not all(
        isinstance(name, str) for name in exporter_options
    ):
        raise ConfigurationError(
            "mkdocs-jupyter html_exporter_options must map names to values"
        )
    for name in ("include", "ignore", "execute_ignore"):
        if not isinstance(value[name], list) or not all(
            isinstance(pattern, str) for pattern in value[name]
        ):
            raise ConfigurationError(
                f"mkdocs-jupyter {name} must be a list of strings"
            )
    _validate_boolean_options(
        "mkdocs-jupyter",
        value,
        (
            "enabled",
            "execute",
            "include_source",
            "ignore_h1_titles",
            "allow_errors",
            "show_input",
            "no_input",
            "no_prompt",
            "include_requirejs",
            "cache",
        ),
    )
    if value["enabled"] and (
        find_spec("nbconvert") is None or find_spec("jupytext") is None
    ):
        raise ConfigurationError(
            "mkdocs-jupyter is enabled, but notebook support is not installed. "
            "nbconvert and jupytext must be installed. "
            "ipykernel is required to execute Python notebooks."
        )
    if exporter_options and find_spec("nbconvert") is not None:
        _validate_notebook_exporter_options(exporter_options)
    _validate_string_options(
        "mkdocs-jupyter",
        value,
        (
            "theme",
            "dark_scheme",
            "kernel_name",
            "highlight_extra_classes",
            "custom_mathjax_url",
            "cache_dir",
            "markdown_cell_processor",
        ),
    )
    selector = value["dark_selector"]
    if selector is not None and not isinstance(selector, str):
        raise ConfigurationError(
            "mkdocs-jupyter dark_selector must be a string or null"
        )
    template = value["custom_template"]
    if template is not None and not isinstance(template, str):
        raise ConfigurationError(
            "mkdocs-jupyter custom_template must be a string or null"
        )
    if template:
        path = (Path(root) / template).resolve()
        if value["enabled"] and not path.is_file():
            raise ConfigurationError(
                f"mkdocs-jupyter custom_template must be a file: {path}"
            )
        value["custom_template"] = str(path)
    if value["markdown_cell_processor"] not in ("jupyter", "mkdocs"):
        raise ConfigurationError(
            "mkdocs-jupyter markdown_cell_processor must be jupyter or mkdocs"
        )
    version = value["mathjax_version"]
    if type(version) is not int or version not in (2, 3, 4):
        raise ConfigurationError(
            "mkdocs-jupyter mathjax_version must be 2, 3 or 4"
        )
    if isinstance(value["toc_depth"], bool) or not isinstance(
        value["toc_depth"], int
    ):
        raise ConfigurationError("mkdocs-jupyter toc_depth must be an integer")
    if not isinstance(value["remove_tag_config"], dict):
        raise ConfigurationError(
            "mkdocs-jupyter remove_tag_config must be a mapping"
        )
    tag_names = {
        "remove_cell_tags",
        "remove_all_outputs_tags",
        "remove_single_output_tags",
        "remove_input_tags",
    }
    tag_config = value["remove_tag_config"]
    _reject_unknown_options(
        "mkdocs-jupyter remove_tag_config", tag_config, tag_names
    )
    for name, tags in tag_config.items():
        if not isinstance(tags, list) or not all(
            isinstance(tag, str) for tag in tags
        ):
            raise ConfigurationError(
                f"mkdocs-jupyter remove_tag_config {name} "
                "must be a list of strings"
            )
    if not isinstance(value["data_files"], dict) or not all(
        isinstance(path, str)
        and isinstance(files, list)
        and all(isinstance(file, str) for file in files)
        for path, files in value["data_files"].items()
    ):
        raise ConfigurationError(
            "mkdocs-jupyter data_files must map paths to lists of strings"
        )
    return value


def _convert_plugins(value: Any, config: dict) -> dict:
    """Convert plugins configuration to something we can work with."""
    plugins: dict[str, Any] = {}
    tags: list[dict[str, Any]] = []
    blogs: list[dict[str, Any]] = []
    rss: list[dict[str, Any]] = []
    social: list[dict[str, Any]] = []
    privacy: list[dict[str, Any]] = []
    optimize: list[dict[str, Any]] = []

    def add(name: Any, data: Any) -> None:
        """Canonicalize Material aliases while preserving tag instances."""
        if not isinstance(name, str):
            raise ConfigurationError("Plugin names must be strings")
        name = name.removeprefix("material/")
        canonical = name
        if name.startswith(("social/", "privacy/", "optimize/")):
            canonical = name.split("/", 1)[0]
        if canonical not in _PLUGIN_UNSUPPORTED_OPTIONS:
            return
        if data is None:
            data = {}
        elif not isinstance(data, dict):
            raise ConfigurationError(f"{name} configuration must be a mapping")
        else:
            data = dict(data)
        for option in _PLUGIN_UNSUPPORTED_OPTIONS[canonical]:
            data.pop(option, None)
        if name == "tags":
            _reject_unknown_options("tags", data, _TAGS_SUPPORTED_OPTIONS)
            tags.append({"name": name, "config": data})
        elif name == "blog":
            blogs.append({"name": name, "config": data})
        elif canonical == "social":
            social.append({"name": name, "config": data})
        elif canonical == "privacy":
            privacy.append(
                {"name": name, "config": _normalize_privacy(data, name)}
            )
        elif canonical == "optimize":
            optimize.append(
                {"name": name, "config": _normalize_optimize(data, name)}
            )
        elif name == "rss":
            rss.append({"name": name, "config": _normalize_rss(data)})
        elif name == "mkdocs-jupyter":
            plugins["jupyter"] = _normalize_jupyter(
                data, root=config["root_dir"]
            )
        else:
            if name in plugins:
                # Independent options cannot be retained by singleton shims.
                # Duplicates are diagnosed; existing precedence is preserved.
                message = (
                    f"Plugin '{name}' was specified multiple times; "
                    "its replacement supports a single configuration"
                )
                warnings.warn(message, stacklevel=3)
                config.setdefault("config_warnings", []).append(message)
                if config.get("strict"):
                    raise ConfigurationError(message)
            plugins[name] = data

    if value is None:
        pass
    # Plugins can be defined as a dict
    elif isinstance(value, dict):
        for name, data in value.items():
            add(name, data)
    # Plugins can also be defined as a list
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                add(item, {})
            elif isinstance(item, dict) and len(item) == 1:
                name, data = next(iter(item.items()))
                add(name, data)
            else:
                raise ConfigurationError(
                    "Plugin entries must be names or single-entry mappings"
                )
    else:
        raise ConfigurationError("plugins must be a list or mapping")

    # Rust owns tags defaults, value validation, scalar coercion and callable
    # lowering. Python validates option names and preserves ordered instances.
    plugins["tags"] = tags
    plugins["blogs"] = blogs

    plugins["rss"] = rss
    # Preserve ordered social instances for native validation and rendering.
    plugins["social"] = social
    plugins["privacy"] = privacy
    plugins["optimize"] = optimize
    plugins["llmstxt"] = _normalize_llmstxt(
        plugins.get("llmstxt", {}), config, "llmstxt" in plugins
    )
    # Search is enabled by default, even when it isn't explicitly configured.
    search = plugins.pop("search", {})
    _reject_unknown_options("search", search, {"enabled", "separator"})
    set_default(search, "enabled", True)
    set_default(search, "separator", '[\\s\\-_,:!=\\[\\]()\\\\"`/]+|\\.(?!\\d)')
    _validate_boolean_options("search", search, ("enabled",))
    _validate_string_options("search", search, ("separator",))
    plugins["search"] = search

    # Normalize metadata into the typed Rust configuration. The Material
    # namespace is removed at admission, so both names share this code path.
    # The configuration is always materialized and enabled by plugin presence.
    present = "meta" in plugins
    meta = plugins.pop("meta", {})
    _reject_unknown_options("meta", meta, {"enabled", "meta_file"})
    set_default(meta, "enabled", present)
    set_default(meta, "meta_file", ".meta.yml")
    _validate_boolean_options("meta", meta, ("enabled",))
    _validate_string_options("meta", meta, ("meta_file",))
    plugins["meta"] = meta

    # Description generation is enabled by plugin presence. Settings are
    # normalized before being passed to the native HTML visitor.
    present = "meta-descriptions" in plugins
    descriptions = plugins.pop("meta-descriptions", {})
    defaults = {
        "enabled": present,
        "export_csv": False,
        "quiet": False,
        "enable_checks": False,
        "min_length": 50,
        "max_length": 160,
        "trim": False,
        "fallback_if_short": False,
    }
    _reject_unknown_options("meta-descriptions", descriptions, set(defaults))
    for name, default in defaults.items():
        set_default(descriptions, name, default)
    _validate_boolean_options(
        "meta-descriptions",
        descriptions,
        (
            "enabled",
            "export_csv",
            "quiet",
            "enable_checks",
            "trim",
            "fallback_if_short",
        ),
    )
    for name in ("min_length", "max_length"):
        length = descriptions[name]
        valid_length = (
            not isinstance(length, bool)
            and isinstance(length, int)
            and 0 <= length <= sys.maxsize
        )
        if not valid_length:
            raise ConfigurationError(
                f"meta-descriptions {name} must be a non-negative integer"
            )
    if descriptions["trim"] and descriptions["max_length"] == 0:
        raise ConfigurationError(
            "meta-descriptions max_length must be positive when trim is enabled"
        )
    plugins["meta_descriptions"] = descriptions

    # Authorship is resolved by the native compatibility module.
    present = "git-authors" in plugins
    authors = plugins.pop("git-authors", {})
    defaults = {
        "enabled": present,
        "enabled_on_serve": True,
        "show_contribution": False,
        "show_line_count": False,
        "show_email_address": True,
        "add_co_authors": False,
        "href": "mailto:{email}",
        "count_empty_lines": True,
        "fallback_to_empty": False,
        "exclude": [],
        "ignore_authors": [],
        "ignore_commits": "",
        "sort_authors_by": "name",
        "authorship_threshold_percent": 0,
        "strict": True,
    }
    _reject_unknown_options("git-authors", authors, set(defaults))
    for name, default in defaults.items():
        set_default(authors, name, default)
    _validate_boolean_options(
        "git-authors",
        authors,
        tuple(
            name for name, value in defaults.items() if isinstance(value, bool)
        ),
    )
    _validate_string_options(
        "git-authors", authors, ("href", "ignore_commits", "sort_authors_by")
    )
    for name in ("exclude", "ignore_authors"):
        _validate_string_list("git-authors", authors, name)
    if authors["sort_authors_by"] not in {"name", "contribution"}:
        raise ConfigurationError(
            "git-authors sort_authors_by must be name or contribution"
        )
    threshold = authors["authorship_threshold_percent"]
    maximum_contribution = 100
    if (
        isinstance(threshold, bool)
        or not isinstance(threshold, int)
        or not 0 <= threshold <= maximum_contribution
    ):
        raise ConfigurationError(
            "git-authors authorship_threshold_percent must be an integer "
            "between 0 and 100"
        )
    try:
        fields = list(Formatter().parse(authors["href"]))
    except ValueError as error:
        raise ConfigurationError(
            f"git-authors href is invalid: {error}"
        ) from error
    if any(
        field is not None
        and (field not in {"email", "name"} or spec or conversion)
        for _, field, spec, conversion in fields
    ):
        raise ConfigurationError(
            "git-authors href supports only {email} and {name}"
        )
    plugins["git_authors"] = authors

    # Git history is queried by the native compatibility module.
    present = "git-revision-date-localized" in plugins
    revision = plugins.pop("git-revision-date-localized", {})
    defaults = {
        "enabled": present,
        "type": "date",
        "locale": None,
        "timezone": "UTC",
        "custom_format": "%d. %B %Y",
        "fallback_to_build_date": False,
        "enable_creation_date": False,
        "enable_git_follow": True,
        "enable_parallel_processing": True,
        "strict": True,
        "exclude": [],
        "ignored_commits_file": None,
    }
    _reject_unknown_options(
        "git-revision-date-localized", revision, set(defaults)
    )
    for name, default in defaults.items():
        set_default(revision, name, default)
    _validate_boolean_options(
        "git-revision-date-localized",
        revision,
        (
            "enabled",
            "fallback_to_build_date",
            "enable_creation_date",
            "enable_git_follow",
            "enable_parallel_processing",
            "strict",
        ),
    )
    _validate_string_options(
        "git-revision-date-localized",
        revision,
        ("type", "timezone", "custom_format"),
    )
    _validate_string_list("git-revision-date-localized", revision, "exclude")
    for name in ("locale", "ignored_commits_file"):
        if revision[name] is not None and not isinstance(revision[name], str):
            raise ConfigurationError(
                f"git-revision-date-localized {name} must be a string or null"
            )
    if revision["type"] not in {
        "date",
        "datetime",
        "iso_date",
        "iso_datetime",
        "timeago",
        "custom",
    }:
        raise ConfigurationError(
            "git-revision-date-localized type must be date, datetime, "
            "iso_date, iso_datetime, timeago or custom"
        )
    plugins["git_revision_date_localized"] = revision

    # Normalize file exclusion without importing or executing the plugin.
    present = "exclude" in plugins
    exclude = plugins.pop("exclude", {})
    _reject_unknown_options("exclude", exclude, {"enabled", "glob", "regex"})
    set_default(exclude, "enabled", present)
    _validate_boolean_options("exclude", exclude, ("enabled",))
    for name in ("glob", "regex"):
        patterns = exclude.get(name)
        if patterns is None or patterns == "":
            patterns = []
        elif isinstance(patterns, str):
            patterns = [patterns]
        if not isinstance(patterns, list) or not all(
            isinstance(pattern, str) for pattern in patterns
        ):
            raise ConfigurationError(
                f"exclude {name} must be a string or a list of strings"
            )
        exclude[name] = patterns
    try:
        for pattern in exclude["regex"]:
            re.compile(pattern)
    except re.error as error:
        raise ConfigurationError(
            f"exclude invalid regular expression {pattern!r}: {error}"
        ) from error
    plugins["exclude"] = exclude

    # Normalize redirects into typed native configuration. The enabled flag is
    # internal; plugin presence retains MkDocs' activation semantics. The
    # configuration is always materialized for Rust.
    present = "redirects" in plugins
    redirects = plugins.pop("redirects", {})
    _reject_unknown_options(
        "redirects", redirects, {"enabled", "redirect_maps"}
    )
    set_default(redirects, "enabled", present)
    _validate_boolean_options("redirects", redirects, ("enabled",))
    set_default(redirects, "redirect_maps", {})
    redirect_maps = redirects["redirect_maps"]
    if not isinstance(redirect_maps, dict) or not all(
        isinstance(source, str) and isinstance(target, str)
        for source, target in redirect_maps.items()
    ):
        raise ConfigurationError(
            "redirects redirect_maps must be a mapping of strings to strings"
        )
    plugins["redirects"] = redirects

    # Normalize API generators without importing or executing either plugin.
    present = "mkdocs-autoapi" in plugins
    autoapi = plugins.pop("mkdocs-autoapi", {})
    defaults = {
        "enabled": present,
        "autoapi_dir": ".",
        "autoapi_file_patterns": ["*.py", "*.pyi"],
        "autoapi_ignore": [],
        "autoapi_keep_files": False,
        "autoapi_generate_api_docs": True,
        "autoapi_add_nav_entry": True,
        "autoapi_root": "autoapi",
    }
    _reject_unknown_options("mkdocs-autoapi", autoapi, set(defaults))
    for name, default in defaults.items():
        set_default(autoapi, name, default)
    _validate_boolean_options(
        "mkdocs-autoapi",
        autoapi,
        ("enabled", "autoapi_keep_files", "autoapi_generate_api_docs"),
    )
    _validate_string_options(
        "mkdocs-autoapi", autoapi, ("autoapi_dir", "autoapi_root")
    )
    if not isinstance(autoapi["autoapi_add_nav_entry"], (str, bool)):
        raise ConfigurationError(
            "mkdocs-autoapi autoapi_add_nav_entry must be a string or boolean"
        )
    for name in ("autoapi_file_patterns", "autoapi_ignore"):
        _validate_string_list("mkdocs-autoapi", autoapi, name)
    if autoapi["enabled"]:
        directory = Path(config["root_dir"], autoapi["autoapi_dir"]).resolve()
        if not directory.is_dir():
            raise ConfigurationError(
                f"mkdocs-autoapi autoapi_dir is not a directory: {directory}"
            )
        autoapi["autoapi_dir"] = str(directory)
    _validate_api_root("mkdocs-autoapi", autoapi, "autoapi_root")
    autoapi["handler"] = (
        plugins.get("mkdocstrings", {}).get("default_handler", "python")
        or "python"
    )
    if autoapi["enabled"] and autoapi["autoapi_generate_api_docs"]:
        if autoapi["handler"] not in {"python", "vba"}:
            raise ConfigurationError(
                "mkdocs-autoapi requires the python or vba mkdocstrings handler"
            )
        plugins.setdefault("mkdocstrings", {})
    plugins["autoapi"] = autoapi

    present = "api-autonav" in plugins
    autonav = plugins.pop("api-autonav", {})
    defaults = {
        "enabled": present,
        "modules": [],
        "module_options": {},
        "exclude": [],
        "nav_section_title": "API Reference",
        "api_root_uri": "reference",
        "nav_item_prefix": (
            '<code class="doc-symbol doc-symbol-nav doc-symbol-module"></code>'
        ),
        "exclude_private": True,
        "show_full_namespace": False,
        "on_implicit_namespace_package": "warn",
    }
    _reject_unknown_options("api-autonav", autonav, set(defaults))
    for name, default in defaults.items():
        set_default(autonav, name, default)
    _validate_boolean_options(
        "api-autonav",
        autonav,
        ("enabled", "exclude_private", "show_full_namespace"),
    )
    _validate_string_options(
        "api-autonav",
        autonav,
        (
            "nav_section_title",
            "api_root_uri",
            "nav_item_prefix",
            "on_implicit_namespace_package",
        ),
    )
    for name in ("modules", "exclude"):
        _validate_string_list("api-autonav", autonav, name)
    if autonav["on_implicit_namespace_package"] not in {
        "raise",
        "warn",
        "skip",
    }:
        raise ConfigurationError(
            "api-autonav on_implicit_namespace_package "
            "must be raise, warn or skip"
        )
    options = autonav["module_options"]
    if not isinstance(options, dict) or not all(
        isinstance(pattern, str)
        and isinstance(local, dict)
        and all(isinstance(key, str) for key in local)
        for pattern, local in options.items()
    ):
        raise ConfigurationError(
            "api-autonav module_options must be a mapping "
            "of strings to mappings"
        )
    try:
        for pattern in [
            *options,
            *(p[3:] for p in autonav["exclude"] if p.startswith("re:")),
        ]:
            re.compile(pattern)
    except re.error as error:
        raise ConfigurationError(
            f"api-autonav invalid regular expression {pattern!r}: {error}"
        ) from error
    if autonav["enabled"]:
        modules = []
        for module in autonav["modules"]:
            module_path = Path(config["root_dir"], module).resolve()
            if not module_path.is_dir() and not (
                module_path.is_file() and module_path.suffix == ".py"
            ):
                raise ConfigurationError(
                    "api-autonav module is not a Python file or directory: "
                    f"{module_path}"
                )
            modules.append(str(module_path))
        autonav["modules"] = modules
        # Upstream enables mkdocstrings when omitted.
        plugins.setdefault("mkdocstrings", {})
    _validate_api_root("api-autonav", autonav, "api_root_uri")
    plugins["api_autonav"] = autonav

    # Normalize the complete mkdocs-minify-plugin configuration surface. Asset
    # settings are retained for the dedicated copy/output stage; the inline
    # switches are Zensical extensions handled by the final HTML pass. The
    # configuration is always materialized and enabled by plugin presence.
    present = "minify" in plugins
    minify = plugins.pop("minify", {})
    boolean_defaults = {
        "enabled": present,
        "minify_html": False,
        "minify_js": False,
        "minify_css": False,
        "minify_inline_js": False,
        "minify_inline_css": False,
        "cache_safe": False,
    }
    _reject_unknown_options(
        "minify",
        minify,
        set(boolean_defaults)
        | {
            "js_files",
            "css_files",
            "htmlmin_opts",
        },
    )
    for name, default in boolean_defaults.items():
        set_default(minify, name, default)
    _validate_boolean_options("minify", minify, boolean_defaults)
    for name in ("js_files", "css_files"):
        set_default(minify, name, [])
        files = minify[name]
        if isinstance(files, str):
            minify[name] = [files]
        elif not isinstance(files, list) or not all(
            isinstance(file, str) for file in files
        ):
            raise ConfigurationError(
                f"minify {name} must be a string or a list of strings"
            )

    set_default(minify, "htmlmin_opts", {})
    if not isinstance(minify["htmlmin_opts"], dict):
        raise ConfigurationError("minify htmlmin_opts must be a mapping")
    htmlmin_opts = dict(minify["htmlmin_opts"])
    boolean_defaults = {
        "remove_comments": False,
        "remove_empty_space": False,
        "remove_all_empty_space": False,
        "reduce_empty_attributes": True,
        "reduce_boolean_attributes": False,
        "remove_optional_attribute_quotes": True,
        "convert_charrefs": True,
        "keep_pre": False,
    }
    _reject_unknown_options(
        "minify htmlmin_opts",
        htmlmin_opts,
        set(boolean_defaults) | {"pre_tags", "pre_attr"},
    )
    for name, default in boolean_defaults.items():
        set_default(htmlmin_opts, name, default)
    _validate_boolean_options(
        "minify htmlmin_opts", htmlmin_opts, boolean_defaults
    )
    set_default(htmlmin_opts, "pre_tags", ["pre", "textarea"])
    if not isinstance(htmlmin_opts["pre_tags"], list) or not all(
        isinstance(tag, str) for tag in htmlmin_opts["pre_tags"]
    ):
        raise ConfigurationError(
            "minify htmlmin_opts pre_tags must be a list of strings"
        )
    set_default(htmlmin_opts, "pre_attr", "pre")
    _validate_string_options("minify htmlmin_opts", htmlmin_opts, ("pre_attr",))
    minify["htmlmin_opts"] = htmlmin_opts
    plugins["minify"] = minify

    # Normalize mkdocs-literate-nav without importing or executing the plugin.
    # Python retains extension objects and callables for the narrow Markdown
    # rendering boundary; Rust owns discovery and navigation resolution. The
    # configuration is always materialized and enabled by plugin presence, and
    # its Markdown settings belong to its private parser.
    present = "literate-nav" in plugins
    literate_nav = plugins.pop("literate-nav", {})
    _reject_unknown_options(
        "literate-nav",
        literate_nav,
        {
            "enabled",
            "nav_file",
            "implicit_index",
            "tab_length",
            "markdown_extensions",
        },
    )
    set_default(literate_nav, "enabled", present)
    set_default(literate_nav, "nav_file", "SUMMARY.md")
    set_default(literate_nav, "implicit_index", False)
    set_default(literate_nav, "tab_length", 4)
    _validate_boolean_options(
        "literate-nav", literate_nav, ("enabled", "implicit_index")
    )
    _validate_string_options("literate-nav", literate_nav, ("nav_file",))
    if (
        not isinstance(literate_nav["tab_length"], int)
        or isinstance(literate_nav["tab_length"], bool)
        or literate_nav["tab_length"] <= 0
    ):
        raise ConfigurationError(
            "literate-nav tab_length must be a positive integer"
        )

    set_default(literate_nav, "markdown_extensions", [])
    extensions, extension_configs = _convert_plugin_markdown_extensions(
        literate_nav["markdown_extensions"]
    )
    literate_nav["markdown_extensions"] = extensions
    literate_nav["mdx_configs"] = extension_configs
    plugins["literate_nav"] = literate_nav

    # Normalize mkdocs-awesome-nav without importing or executing the plugin.
    # Rust owns discovery, YAML parsing, matching and navigation resolution.
    # The configuration is always materialized and enabled by plugin presence.
    present = "awesome-nav" in plugins
    awesome_nav = plugins.pop("awesome-nav", {})
    _reject_unknown_options(
        "awesome-nav", awesome_nav, {"enabled", "filename", "logs"}
    )
    set_default(awesome_nav, "enabled", present)
    _validate_boolean_options("awesome-nav", awesome_nav, ("enabled",))
    set_default(awesome_nav, "filename", ".nav.yml")
    if (
        not isinstance(awesome_nav["filename"], str)
        or not awesome_nav["filename"]
    ):
        raise ConfigurationError(
            "awesome-nav filename must be a non-empty string"
        )
    set_default(awesome_nav, "logs", {})
    if not isinstance(awesome_nav["logs"], dict):
        raise ConfigurationError("awesome-nav logs must be a mapping")
    logs = dict(awesome_nav["logs"])
    log_names = ("nav_override", "root_title", "root_hide", "no_matches")
    _reject_unknown_options("awesome-nav log", logs, set(log_names))
    for name in log_names:
        set_default(logs, name, None)
        if logs[name] not in (None, "info", "warning", "error"):
            raise ConfigurationError(
                f"awesome-nav log {name} must be info, warning or error "
                "(or null)"
            )
    awesome_nav["logs"] = logs
    plugins["awesome_nav"] = awesome_nav

    # Navigation weights are applied after the navigation tree is resolved.
    present = "mkdocs-nav-weight" in plugins
    nav_weight = plugins.pop("mkdocs-nav-weight", {})
    defaults = {
        "enabled": present,
        "section_renamed": False,
        "index_weight": -10,
        "warning": True,
        "reverse": False,
        "headless_included": False,
        "default_page_weight": 0,
    }
    _reject_unknown_options("mkdocs-nav-weight", nav_weight, set(defaults))
    for option, default in defaults.items():
        set_default(nav_weight, option, default)
    _validate_boolean_options(
        "mkdocs-nav-weight",
        nav_weight,
        (
            "enabled",
            "section_renamed",
            "warning",
            "reverse",
            "headless_included",
        ),
    )
    for option in ("index_weight", "default_page_weight"):
        if not isinstance(nav_weight[option], (int, float)):
            raise ConfigurationError(
                f"mkdocs-nav-weight {option} must be a number"
            )
    plugins["nav_weight"] = nav_weight

    # Offline is always materialized for Rust and enabled by plugin presence.
    present = "offline" in plugins
    offline = plugins.pop("offline", {})
    _reject_unknown_options("offline", offline, {"enabled"})
    set_default(offline, "enabled", present)
    _validate_boolean_options("offline", offline, ("enabled",))
    plugins["offline"] = offline

    # Mike signals versioned builds through an environment variable. During
    # one, we read its plugin configuration and mirror Mike's site URL
    # adjustment; support is currently limited to our theme. Explicit plugin
    # configurations are also normalized outside a versioned build.
    version = os.environ.get("MIKE_DOCS_VERSION")
    if "mike" in plugins or (version and config.get("site_url")):
        mike = plugins.pop("mike", {})
        string_defaults = {
            "alias_type": "symlink",
            "deploy_prefix": "",
        }
        nullable_strings = ("redirect_template", "canonical_version")
        _reject_unknown_options(
            "mike",
            mike,
            {
                "enabled",
                "version_selector",
                *string_defaults,
                *nullable_strings,
            },
        )
        set_default(mike, "version_selector", True)
        _validate_boolean_options("mike", mike, ("enabled", "version_selector"))
        for name, default in string_defaults.items():
            set_default(mike, name, default)
        _validate_string_options("mike", mike, string_defaults)
        for name in nullable_strings:
            set_default(mike, name, None)
            if mike[name] is not None and not isinstance(mike[name], str):
                raise ConfigurationError(
                    f"mike {name} must be a string or null"
                )
        # Disabled plugins must not affect the theme or versioned site URL.
        if mike.get("enabled", True):
            plugins["mike"] = mike

    # Validate settings for plugins enabled through Markdown extensions.
    if "autorefs" in plugins:
        autorefs = plugins["autorefs"]
        _reject_unknown_options(
            "autorefs",
            autorefs,
            {"enabled", "resolve_closest", "link_titles", "strip_title_tags"},
        )
        set_default(autorefs, "resolve_closest", False)
        set_default(autorefs, "link_titles", "auto")
        set_default(autorefs, "strip_title_tags", "auto")
        _validate_boolean_options(
            "autorefs", autorefs, ("enabled", "resolve_closest")
        )
        for name, modes in (
            ("link_titles", ("auto", "external")),
            ("strip_title_tags", ("auto",)),
        ):
            setting = autorefs[name]
            if not (
                isinstance(setting, bool)
                or (isinstance(setting, str) and setting in modes)
            ):
                choices = ", ".join(repr(mode) for mode in modes)
                raise ConfigurationError(
                    f"autorefs {name} must be a boolean or {choices}"
                )

    if "callouts" in plugins:
        callouts = plugins["callouts"]
        _reject_unknown_options("callouts", callouts, {"enabled"})
        _validate_boolean_options("callouts", callouts, ("enabled",))

    if "gh-admonitions" in plugins:
        gh_admonitions = plugins["gh-admonitions"]
        _reject_unknown_options("gh-admonitions", gh_admonitions, {"enabled"})
        _validate_boolean_options(
            "gh-admonitions", gh_admonitions, ("enabled",)
        )

    if "markdown-exec" in plugins:
        markdown_exec = plugins["markdown-exec"]
        _reject_unknown_options(
            "markdown-exec", markdown_exec, {"enabled", "ansi", "languages"}
        )
        _validate_boolean_options("markdown-exec", markdown_exec, ("enabled",))
        if "ansi" in markdown_exec:
            ansi = markdown_exec["ansi"]
            if not isinstance(ansi, bool) and ansi not in {
                "auto",
                "off",
                "required",
            }:
                raise ConfigurationError(
                    "markdown-exec ansi must be 'auto', 'off', 'required', "
                    "true or false"
                )
        if "languages" in markdown_exec:
            languages = markdown_exec["languages"]
            supported = {
                "bash",
                "console",
                "md",
                "markdown",
                "py",
                "python",
                "pycon",
                "pyodide",
                "sh",
                "tree",
            }
            if languages is not None and (
                not isinstance(languages, list)
                or not all(
                    isinstance(language, str) and language in supported
                    for language in languages
                )
            ):
                raise ConfigurationError(
                    "markdown-exec languages must be a list of supported "
                    "language names or null"
                )

    if "mkdocstrings" in plugins:
        mkdocstrings = plugins["mkdocstrings"]
        string_options = {"default_handler", "locale"}
        _reject_unknown_options(
            "mkdocstrings",
            mkdocstrings,
            string_options
            | {
                "enabled",
                "enable_inventory",
                "handlers",
                "custom_templates",
            },
        )
        _validate_boolean_options("mkdocstrings", mkdocstrings, ("enabled",))
        if mkdocstrings.get("enable_inventory") is not None and not isinstance(
            mkdocstrings["enable_inventory"], bool
        ):
            raise ConfigurationError(
                "mkdocstrings enable_inventory must be a boolean or null"
            )
        if (
            "handlers" in mkdocstrings
            and mkdocstrings["handlers"] is not None
            and not isinstance(mkdocstrings["handlers"], dict)
        ):
            raise ConfigurationError(
                "mkdocstrings handlers must be a mapping or null"
            )
        if (
            "custom_templates" in mkdocstrings
            and mkdocstrings["custom_templates"] is not None
            and not isinstance(mkdocstrings["custom_templates"], str)
        ):
            raise ConfigurationError(
                "mkdocstrings custom_templates must be a string or null"
            )
        _validate_string_options("mkdocstrings", mkdocstrings, string_options)

    if "glightbox" in plugins:
        glightbox = plugins["glightbox"]
        string_options = {"width", "height"}
        boolean_options = {
            "enabled",
            "auto",
            "auto_themed",
            "auto_caption",
        }
        _reject_unknown_options(
            "glightbox",
            glightbox,
            string_options
            | boolean_options
            | {
                "skip_classes",
                "caption_position",
                "manual",
            },
        )
        _validate_string_options("glightbox", glightbox, string_options)
        if "skip_classes" in glightbox and (
            not isinstance(glightbox["skip_classes"], list)
            or not all(
                isinstance(name, str) for name in glightbox["skip_classes"]
            )
        ):
            raise ConfigurationError(
                "glightbox skip_classes must be a list of strings"
            )
        _validate_boolean_options("glightbox", glightbox, boolean_options)
        if "caption_position" in glightbox and glightbox[
            "caption_position"
        ] not in {"bottom", "top", "left", "right"}:
            raise ConfigurationError(
                "glightbox caption_position must be 'bottom', 'top', 'left' "
                "or 'right'"
            )
        if (
            "manual" in glightbox
            and glightbox["manual"] is not None
            and not isinstance(glightbox["manual"], bool)
        ):
            raise ConfigurationError(
                "glightbox manual must be a boolean or null"
            )

    # These plugins only transform rendered Markdown images. Their settings
    # are forwarded to the corresponding section of the media extension.
    for name, string_options, boolean_options in (
        (
            "mkdocs-video",
            {"mark", "video_type"},
            {
                "enabled",
                "is_video",
                "video_muted",
                "video_loop",
                "video_controls",
                "video_autoplay",
            },
        ),
        (
            "mkdocs-audio",
            {"mark", "audio_type"},
            {"enabled", "audio_loop", "audio_controls", "audio_autoplay"},
        ),
    ):
        if name not in plugins:
            continue
        media = plugins[name]
        _reject_unknown_options(
            name, media, string_options | boolean_options | {"css_style"}
        )
        _validate_string_options(name, media, string_options)
        _validate_boolean_options(name, media, boolean_options)
        if "css_style" in media and not isinstance(media["css_style"], dict):
            raise ConfigurationError(f"{name} css_style must be a mapping")

    if "macros" in plugins:
        macros = plugins["macros"]
        string_options = {
            "module_name",
            "include_dir",
            "force_render_paths",
            "j2_block_start_string",
            "j2_block_end_string",
            "j2_variable_start_string",
            "j2_variable_end_string",
            "j2_comment_start_string",
            "j2_comment_end_string",
        }
        list_options = {"modules", "j2_extensions"}
        boolean_options = {
            "enabled",
            "render_by_default",
            "on_error_fail",
            "verbose",
        }
        _reject_unknown_options(
            "macros",
            macros,
            string_options
            | list_options
            | boolean_options
            | {
                "include_yaml",
                "on_undefined",
            },
        )
        _validate_string_options("macros", macros, string_options)
        for name in list_options:
            if name in macros and (
                not isinstance(macros[name], list)
                or not all(isinstance(item, str) for item in macros[name])
            ):
                raise ConfigurationError(
                    f"macros {name} must be a list of strings"
                )
        _validate_boolean_options("macros", macros, boolean_options)
        if "include_yaml" in macros:
            include_yaml = macros["include_yaml"]
            valid_list = isinstance(include_yaml, list) and all(
                isinstance(path, str) for path in include_yaml
            )
            valid_mapping = isinstance(include_yaml, dict) and all(
                isinstance(name, str) and isinstance(path, str)
                for name, path in include_yaml.items()
            )
            if not valid_list and not valid_mapping:
                raise ConfigurationError(
                    "macros include_yaml must be a list of strings or a "
                    "mapping of strings to strings"
                )
        if "on_undefined" in macros and macros["on_undefined"] not in (
            "keep",
            "silent",
            "strict",
            "lax",
        ):
            raise ConfigurationError(
                "macros on_undefined must be 'keep', 'silent', "
                "'strict', or 'lax'"
            )

    if "markdownextradata" in plugins:
        markdownextradata = plugins["markdownextradata"]
        _reject_unknown_options(
            "markdownextradata",
            markdownextradata,
            {"enabled", "data", "jinja_options"},
        )
        _validate_boolean_options(
            "markdownextradata", markdownextradata, ("enabled",)
        )
        if (
            "data" in markdownextradata
            and markdownextradata["data"] is not None
        ):
            _validate_string_options(
                "markdownextradata", markdownextradata, ("data",)
            )
        if "jinja_options" in markdownextradata and not isinstance(
            markdownextradata["jinja_options"], dict
        ):
            raise ConfigurationError(
                "markdownextradata jinja_options must be a mapping"
            )

    if "include-markdown" in plugins:
        include_markdown = plugins["include-markdown"]
        _reject_unknown_options(
            "include-markdown",
            include_markdown,
            {
                "enabled",
                "opening_tag",
                "closing_tag",
                "encoding",
                "preserve_includer_indent",
                "dedent",
                "directives",
                "include_from_url",
            },
        )
        _validate_boolean_options(
            "include-markdown",
            include_markdown,
            (
                "enabled",
                "preserve_includer_indent",
                "dedent",
                "include_from_url",
            ),
        )
        _validate_string_options(
            "include-markdown",
            include_markdown,
            ("opening_tag", "closing_tag", "encoding"),
        )
        for option in ("opening_tag", "closing_tag", "encoding"):
            if option in include_markdown and not include_markdown[option]:
                raise ConfigurationError(
                    f"include-markdown {option} must not be empty"
                )
        if "directives" in include_markdown:
            directives = include_markdown["directives"]
            if not isinstance(directives, dict):
                raise ConfigurationError(
                    "include-markdown directives must be a mapping"
                )
            _reject_unknown_options(
                "include-markdown directives",
                directives,
                {"include", "include-markdown"},
            )
            if any(
                not isinstance(value, str)
                or not value
                or any(character.isspace() for character in value)
                for value in directives.values()
            ):
                raise ConfigurationError(
                    "include-markdown directives must contain "
                    "nonempty names without whitespace"
                )

    if "table-reader" in plugins:
        table_reader = plugins["table-reader"]
        _reject_unknown_options(
            "table-reader",
            table_reader,
            {
                "enabled",
                "data_path",
                "allow_missing_files",
                "select_readers",
            },
        )
        _validate_boolean_options(
            "table-reader", table_reader, ("enabled", "allow_missing_files")
        )
        _validate_string_options("table-reader", table_reader, ("data_path",))

        if "data_path" in table_reader:
            root = Path(config["root_dir"]).resolve()
            data_path = Path(table_reader["data_path"])
            if not data_path.is_absolute():
                data_path = root / data_path
            if not data_path.resolve().is_relative_to(root):
                raise ConfigurationError(
                    "table-reader data_path must be within project root"
                )

        if "select_readers" in table_reader:
            selected = table_reader["select_readers"]
            if not isinstance(selected, list) or not all(
                isinstance(reader, str) for reader in selected
            ):
                raise ConfigurationError(
                    "table-reader select_readers must be a list of reader names"
                )
            if unsupported := set(selected) - set(TABLE_READERS):
                reader = min(unsupported)
                raise ConfigurationError(
                    f"unknown table-reader reader: {reader}"
                )

    # Add one level of indirection by moving every plugin configuration into a
    # `config` property, matching Material's template-facing representation.
    wrapped = {name: {"config": plugin} for name, plugin in plugins.items()}
    _apply_offline_plugin(config, wrapped)
    _apply_mike_plugin(config, wrapped, version)
    return wrapped


def _apply_offline_plugin(config: dict, plugins: dict[str, Any]) -> None:
    """Apply project-wide effects of the offline plugin."""
    offline = plugins["offline"]["config"]
    if not offline["enabled"]:
        return

    # Ensure correct resolution of links when viewing the site from the file
    # system by disabling directory URLs.
    config["use_directory_urls"] = False

    # Append iframe-worker to polyfills/shims.
    if not any(
        "iframe-worker"
        in (url.get("path", "") if isinstance(url, dict) else url)
        for url in config["extra"]["polyfills"]
    ):
        config["extra"]["polyfills"].append(
            {
                "path": "https://unpkg.com/iframe-worker/shim",
                "type": "text/javascript",
                "async": False,
                "defer": False,
            }
        )


def _apply_mike_plugin(
    config: dict,
    plugins: dict[str, Any],
    version: str | None,
) -> None:
    """Apply project-wide effects of a mike versioned build."""
    if not version or not config.get("site_url") or "mike" not in plugins:
        return
    mike = plugins["mike"]["config"]

    # Copied and adapted from Mike's plugin implementation.
    version = mike["canonical_version"] or version
    config["site_url"] = urljoin(config["site_url"], version)
