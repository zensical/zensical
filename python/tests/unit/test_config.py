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

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import yaml
from markdown import Markdown
from pymdownx.superfences import fence_div_format

import zensical.config as cfg_module
from zensical.config import (
    ConfigurationError,
    get_builtin_theme_dir,
    get_theme_dir,
    parse_config,
    parse_mkdocs_config,
)
from zensical.extensions.autorefs import AutorefsExtension
from zensical.extensions.glightbox import GlightboxExtension
from zensical.extensions.macros import MacrosExtension
from zensical.extensions.media import MediaExtension
from zensical.extensions.mkdocstrings import MkdocstringsExtension
from zensical.extensions.table_reader import TableReaderExtension

if TYPE_CHECKING:
    from collections.abc import Generator


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_toml_config(tmp_path: Path, **project_keys: Any) -> Path:
    """Write a minimal `zensical.toml` with the given project keys."""
    docs_dir = project_keys.get("docs_dir", "docs")
    if docs_dir and not str(docs_dir).startswith(".."):
        tmp_path.joinpath(docs_dir).mkdir(exist_ok=True)

    lines = ["[project]", 'site_name = "test"']
    for key, value in project_keys.items():
        if isinstance(value, bool):
            formatted = "true" if value else "false"
        elif isinstance(value, (int, float)):
            formatted = str(value)
        else:
            formatted = f'"{value}"'
        lines.append(f"{key} = {formatted}")

    config_file = tmp_path / "zensical.toml"
    config_file.write_text("\n".join(lines) + "\n")
    return config_file


def _minimal_yaml(**extra_keys: object) -> str:
    """Build a minimal mkdocs.yml YAML string with the required scaffolding."""
    base: dict[str, Any] = {
        "site_name": "Test Site",
        "theme": {"name": "material"},
        "extra": {},
        "plugins": [],
        "mdx_configs": {},
    }
    base.update(extra_keys)
    return yaml.dump(base)


def _write_mkdocs_config(tmp_path: Path, yaml_str: str) -> Path:
    """Create the `docs` directory and write `mkdocs.yml` content."""
    tmp_path.joinpath("docs").mkdir()
    config_file = tmp_path / "mkdocs.yml"
    config_file.write_text(yaml_str)
    return config_file


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_config() -> Generator[None, None, None]:
    """Reset the global _CONFIG before and after each test."""
    cfg_module._CONFIG = None
    yield
    cfg_module._CONFIG = None


@pytest.mark.parametrize(
    "setting", [None, "info", "warn", "ignore", "relative_to_docs"]
)
@pytest.mark.parametrize("nested", [True, False])
def test_absolute_links_relative_to_docs_configuration(
    tmp_path: Path, setting: str | None, nested: bool
) -> None:
    # Only the special MkDocs value is enabled, with either supported nesting.
    validation = {} if setting is None else {"absolute_links": setting}
    if nested:
        validation = {"links": validation}
    config_file = _write_mkdocs_config(
        tmp_path, _minimal_yaml(validation=validation)
    )

    config = parse_config(str(config_file))

    enabled = config["validation"]["absolute_links_relative_to_docs"]
    assert enabled is (setting == "relative_to_docs")


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("mkdocs_setting", [None, "ignore", "relative_to_docs"])
def test_zensical_absolute_links_setting_overrides_mkdocs(
    tmp_path: Path, enabled: bool, mkdocs_setting: str | None
) -> None:
    # A flat Zensical boolean is used alone or with a nested MkDocs alias.
    validation: dict[str, Any] = {"absolute_links_relative_to_docs": enabled}
    if mkdocs_setting is not None:
        validation["links"] = {"absolute_links": mkdocs_setting}
    config_file = _write_mkdocs_config(
        tmp_path, _minimal_yaml(validation=validation)
    )

    config = parse_config(str(config_file))

    # The explicit Zensical value is retained even when the alias disagrees.
    assert config["validation"]["absolute_links_relative_to_docs"] is enabled


@pytest.mark.parametrize("enabled", [True, False])
def test_complete_zensical_validation_shape(
    tmp_path: Path, enabled: bool
) -> None:
    # Every native flag is supplied together in the flat Zensical shape.
    validation = {
        "unresolved_references": enabled,
        "unresolved_footnotes": enabled,
        "unused_definitions": enabled,
        "unused_footnotes": enabled,
        "shadowed_definitions": enabled,
        "shadowed_footnotes": enabled,
        "invalid_links": enabled,
        "invalid_link_anchors": enabled,
        "absolute_links_relative_to_docs": enabled,
    }
    config_file = _write_mkdocs_config(
        tmp_path, _minimal_yaml(validation=validation)
    )

    config = parse_config(str(config_file))

    assert config["validation"] == validation


@pytest.mark.parametrize("level", ["warn", "info", "ignore"])
@pytest.mark.parametrize("nested", [True, False])
def test_complete_mkdocs_validation_shape(
    tmp_path: Path, level: str, nested: bool
) -> None:
    # The complete MkDocs tree is supplied, including navigation-only options.
    validation: dict[str, Any] = {
        "nav": {
            "omitted_files": level,
            "not_found": level,
            "absolute_links": level,
        },
        "links": {
            "not_found": level,
            "anchors": level,
            "absolute_links": "relative_to_docs",
            "unrecognized_links": level,
        },
    }
    if not nested:
        validation = {**validation["links"], "omitted_files": level}
    config_file = _write_mkdocs_config(
        tmp_path, _minimal_yaml(validation=validation)
    )

    config = parse_config(str(config_file))

    # Supported checks are normalized; native source checks keep their defaults.
    assert config["validation"] == {
        "unresolved_references": False,
        "unresolved_footnotes": False,
        "unused_definitions": False,
        "unused_footnotes": False,
        "shadowed_definitions": False,
        "shadowed_footnotes": False,
        "invalid_links": level != "ignore",
        "invalid_link_anchors": level != "ignore",
        "absolute_links_relative_to_docs": True,
    }


@pytest.mark.parametrize("enabled", [True, False])
def test_zensical_link_validation_overrides_mkdocs(
    tmp_path: Path, enabled: bool
) -> None:
    # Opposite values are supplied in the two shapes for both existing checks.
    level = "ignore" if enabled else "warn"
    validation = {
        "invalid_links": enabled,
        "invalid_link_anchors": enabled,
        "links": {"not_found": level, "anchors": level},
    }
    config_file = _write_mkdocs_config(
        tmp_path, _minimal_yaml(validation=validation)
    )

    config = parse_config(str(config_file))

    assert config["validation"]["invalid_links"] is enabled
    assert config["validation"]["invalid_link_anchors"] is enabled


def test_nested_mkdocs_link_settings_override_shorthand(tmp_path: Path) -> None:
    # Shorthand aliases are overridden by explicit nested link settings.
    validation = {
        "not_found": "warn",
        "anchors": "ignore",
        "absolute_links": "relative_to_docs",
        "links": {
            "not_found": "ignore",
            "anchors": "warn",
            "absolute_links": "ignore",
        },
    }
    config_file = _write_mkdocs_config(
        tmp_path, _minimal_yaml(validation=validation)
    )

    config = parse_config(str(config_file))

    assert config["validation"]["invalid_links"] is False
    assert config["validation"]["invalid_link_anchors"] is True
    assert config["validation"]["absolute_links_relative_to_docs"] is False


def test_nav_paths_are_preserved_for_page_lookup(tmp_path: Path) -> None:
    # Original paths are retained until navigation pages are resolved.
    nav = [
        {"Home": "./index.md"},
        "./about.md",
        {
            "Examples": [
                {"Basic": "./examples/./basic.md"},
                {"Back": "examples/../index.md"},
                {"Outside": "../outside.md"},
            ]
        },
        {"Site": "https://example.com/./page.md"},
        {"Absolute": "/./page.md"},
    ]
    config_file = _write_mkdocs_config(tmp_path, _minimal_yaml(nav=nav))

    config = parse_config(str(config_file))

    home, about, examples, site, absolute = config["nav"]
    assert home["url"] == "./index.md"
    assert home["is_index"] is True
    assert about["url"] == "./about.md"
    assert [child["url"] for child in examples["children"]] == [
        "./examples/./basic.md",
        "examples/../index.md",
        "../outside.md",
    ]
    assert examples["children"][1]["is_index"] is True
    assert site["url"] == "https://example.com/./page.md"
    assert absolute["url"] == "/./page.md"


@pytest.mark.parametrize("named", [False, True])
@pytest.mark.parametrize(
    "path",
    [
        "./guide/../page.md?lang=en",
        "./guide/../page.md#section",
        "./guide/../page.md?file=examples/../guide.md#examples/../section.md",
        "viewer.html?file=examples/../guide.md",
        "index.html#examples/../guide.md",
        "?file=examples/../guide.md",
        "#examples/../guide.md",
        "https://example.com/./page.md?lang=en#section",
        "//example.com/./page.md?lang=en#section",
        "/./page.md?lang=en#section",
    ],
)
def test_nav_queries_and_fragments_are_preserved_for_page_lookup(
    tmp_path: Path, named: bool, path: str
) -> None:
    # Named and shorthand entries are supplied with URL components.
    entry = {"Page": path} if named else path
    config_file = _write_mkdocs_config(tmp_path, _minimal_yaml(nav=[entry]))

    config = parse_config(str(config_file))

    # The complete URL is retained for page lookup and unresolved links.
    assert config["nav"][0]["url"] == path


def test_site_dir_cant_be_empty(tmp_path: Path) -> None:
    config_file = _write_toml_config(tmp_path, site_dir="")
    with pytest.raises(ConfigurationError, match="empty"):
        parse_config(str(config_file))


def test_site_dir_cant_go_up(tmp_path: Path) -> None:
    config_file = _write_toml_config(tmp_path, site_dir="../site")
    with pytest.raises(ConfigurationError, match="within"):
        parse_config(str(config_file))


def test_docs_dir_cant_be_empty(tmp_path: Path) -> None:
    config_file = _write_toml_config(tmp_path, docs_dir="")
    with pytest.raises(ConfigurationError, match="empty"):
        parse_config(str(config_file))


def test_docs_dir_cant_go_up(tmp_path: Path) -> None:
    config_file = _write_toml_config(tmp_path, docs_dir="../docs")
    with pytest.raises(ConfigurationError, match="within"):
        parse_config(str(config_file))


def test_docs_dir_must_exist(tmp_path: Path) -> None:
    config_file = _write_toml_config(tmp_path, docs_dir="docs")
    # Remove the auto-created docs directory to trigger the existence check.
    tmp_path.joinpath("docs").rmdir()
    with pytest.raises(ConfigurationError, match="does not exist"):
        parse_config(str(config_file))


def test_site_dir_docs_dir_cant_be_equal(tmp_path: Path) -> None:
    config_file = _write_toml_config(tmp_path, site_dir="same", docs_dir="same")
    with pytest.raises(ConfigurationError, match="must be different"):
        parse_config(str(config_file))


@pytest.mark.parametrize(
    "watch_path",
    [
        "mkdocs.yml",
        "./mkdocs.yml",
        "{root}/mkdocs.yml",
        ".",
        "aliases/config.yml",
        "aliases",
    ],
)
def test_watch_excludes_config_file(tmp_path: Path, watch_path: str) -> None:
    # Keep another file with the same name in the extra watched files.
    extras = tmp_path / "extras"
    extras.mkdir()
    other_config = extras / "mkdocs.yml"
    other_config.write_text("site_name: Other\n", encoding="utf-8")

    # Cover symlinks as direct watch entries and inside watched directories.
    if watch_path.startswith("aliases"):
        aliases = tmp_path / "aliases"
        aliases.mkdir()
        try:
            (aliases / "config.yml").symlink_to(tmp_path / "mkdocs.yml")
        except OSError as error:
            pytest.skip(f"symbolic links unavailable: {error}")

    config_file = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(
            watch=["extras", watch_path.format(root=tmp_path.as_posix())]
        ),
    )

    parsed = parse_config(str(config_file))

    # The config is already watched by Rust; unrelated files must stay watched.
    assert {path for path, _ in parsed["watched_files"]} == {
        str(other_config.resolve())
    }


# ---------------------------------------------------------------------------
# Markdown extensions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value", [None, [], {}, ["abbr"], {"abbr": {}}, ["extra"], ["codehilite"]]
)
@pytest.mark.parametrize(
    "source",
    ["```\n<tag>\n```", "- Example\n\n    ```\n    <tag>\n    ```"],
)
def test_superfences_is_always_enabled(value: Any, source: str) -> None:
    # Fenced code is supported with empty or unrelated extension settings.
    extensions, configs = cfg_module._convert_markdown_extensions(value)

    markdown = Markdown(extensions=extensions, extension_configs=configs)
    rendered = markdown.convert(source)

    # Both top-level and nested fences are rendered as escaped code blocks.
    assert extensions.count("pymdownx.superfences") == 1
    assert configs["pymdownx.superfences"] == {}
    assert "<pre>" in rendered
    assert "&lt;tag&gt;" in rendered


@pytest.mark.parametrize(
    "value",
    [
        [{"pymdownx.superfences": {"preserve_tabs": True}}],
        {"pymdownx.superfences": {"preserve_tabs": True}},
        {"pymdownx": {"superfences": {"preserve_tabs": True}}},
    ],
)
def test_explicit_superfences_configuration_is_preserved(value: Any) -> None:
    # SuperFences options can be supplied in YAML or either supported TOML form.
    extensions, configs = cfg_module._convert_markdown_extensions(value)

    # The extension is added once and its explicit options are retained.
    assert extensions.count("pymdownx.superfences") == 1
    assert configs["pymdownx.superfences"] == {"preserve_tabs": True}


@pytest.mark.parametrize(
    "value",
    [
        ["admonition", "extra", "pymdownx.superfences"],
        {"admonition": {}, "extra": {}, "pymdownx.superfences": {}},
        ["admonition", "extra"],
    ],
)
def test_superfences_renders_nested_code_after_extra(value: Any) -> None:
    # The basic fence processor from extra is replaced by SuperFences.
    extensions, configs = cfg_module._convert_markdown_extensions(value)
    markdown = Markdown(extensions=extensions, extension_configs=configs)

    rendered = markdown.convert(
        "# Example\n\n!!! note\n\n    ```python"
        '\n    # This is code, not a heading\n    print("hello")\n    ```'
    )

    assert rendered.count("<h1") == 1
    assert rendered.count("<pre") == 1
    assert "```" not in rendered


def test_explicit_superfences_keeps_its_position_and_custom_fences() -> None:
    # Custom fences and extension order are retained
    # when a fallback is unnecessary.
    value = [
        "extra",
        {
            "pymdownx.superfences": {
                "custom_fences": [
                    {
                        "name": "diagram",
                        "class": "diagram",
                        "format": fence_div_format,
                    }
                ]
            }
        },
        "abbr",
    ]
    extensions, configs = cfg_module._convert_markdown_extensions(value)
    markdown = Markdown(extensions=extensions, extension_configs=configs)

    rendered = markdown.convert("```diagram\nA --> B\n```")

    assert (
        extensions.index("extra")
        < extensions.index("pymdownx.superfences")
        < extensions.index("abbr")
    )
    assert rendered == '<div class="diagram">A --&gt; B</div>'


def test_markdown_extensions_are_normalized_without_mutating_input() -> None:
    value = {
        "abbr": None,
        "pymdownx": {
            "highlight": {"linenums": True},
            "blocks": {"tab": None},
        },
        "zensical": {"extensions": {"preview": {}}},
    }

    extensions, configs = cfg_module._convert_markdown_extensions(value)

    assert extensions == [
        "toc",
        "tables",
        "abbr",
        "pymdownx.highlight",
        "pymdownx.blocks.tab",
        "zensical.extensions.preview",
        "pymdownx.superfences",
    ]
    assert configs["abbr"] == {}
    assert configs["pymdownx.highlight"] == {"linenums": True}
    assert value["pymdownx"]["blocks"] == {"tab": None}


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (42, "Markdown extensions must be a list or mapping"),
        ([42], "Markdown extensions must be strings or mappings"),
        (
            [{"abbr": {}, "toc": {}}],
            "Markdown extension mappings must contain one entry",
        ),
        ({42: {}}, "Markdown extension names must be strings"),
        (
            {"abbr": ["invalid"]},
            "Markdown extension configurations must be mappings",
        ),
        ({"pymdownx": []}, "pymdownx Markdown extensions must be a mapping"),
        (
            {"pymdownx": {"blocks": []}},
            "pymdownx.blocks Markdown extensions must be a mapping",
        ),
        ({"zensical": []}, "zensical Markdown extensions must be a mapping"),
        (
            {"zensical": {"extensions": []}},
            "zensical.extensions Markdown extensions must be a mapping",
        ),
    ],
)
def test_markdown_extensions_reject_invalid_configuration(
    value: Any, message: str
) -> None:
    with pytest.raises(ConfigurationError, match=message):
        cfg_module._convert_markdown_extensions(value)


@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize(
    "entry",
    [
        "js/iframe-worker.js",
        {"path": "js/iframe-worker.js"},
        {
            "path": "js/iframe-worker.js",
            "type": "text/javascript",
            "async": True,
            "defer": True,
        },
    ],
)
def test_polyfills_are_normalized_before_plugin_configuration(
    tmp_path: Path, entry: str | dict[str, Any], offline: bool
) -> None:
    config_file = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(
            extra={"polyfills": [entry]},
            plugins={"offline": {"enabled": offline}},
        ),
    )
    config = parse_config(str(config_file))
    expected = {
        "path": "js/iframe-worker.js",
        "type": None,
        "async": False,
        "defer": False,
    }
    if isinstance(entry, dict):
        expected.update(entry)
    # Preserve script options and avoid a duplicate CDN shim in offline mode.
    assert config["extra"]["polyfills"] == [expected]


# ---------------------------------------------------------------------------
# Plugins to Markdown extensions
# ---------------------------------------------------------------------------


class TestPluginShimming:
    """Test that MkDocs plugin entries are shimmed into Markdown extensions."""

    def _parse_yaml(
        self, tmp_path: Path, **yaml_overrides: object
    ) -> dict[str, Any]:
        """Write a minimal mkdocs.yml with overrides and return config."""
        yaml_str = _minimal_yaml(**yaml_overrides)
        config_file = _write_mkdocs_config(tmp_path, yaml_str)
        parse_mkdocs_config(str(config_file))
        config = cfg_module._CONFIG
        assert config is not None
        return config

    def test_plugins_as_yaml_list(self, tmp_path: Path) -> None:
        config = self._parse_yaml(tmp_path, plugins=["glightbox"])
        assert GlightboxExtension.name in config["markdown_extensions"]

    def test_plugins_as_yaml_dict(self, tmp_path: Path) -> None:
        config = self._parse_yaml(tmp_path, plugins={"glightbox": {}})
        assert GlightboxExtension.name in config["markdown_extensions"]

    def test_ignored_plugin_settings_do_not_affect_hashes_or_shims(
        self, tmp_path: Path
    ) -> None:
        plugins: dict[str, dict[str, Any]] = {
            "callouts": {},
            "glightbox": {"auto": False},
            "mike": {"version_selector": False},
            "mkdocstrings": {"enabled": False},
            "search": {"separator": r"\s+"},
            "material/tags": {"enabled": False},
        }
        baseline = self._parse_yaml(tmp_path, plugins=plugins)
        for name, options in {
            "callouts": {"aliases": False, "breakless_lists": False},
            "glightbox": {"slide_effect": "fade"},
            "mike": {"javascript_dir": "scripts"},
            "mkdocstrings": {"watch": ["src"]},
            "search": {"lang": ["en", "fr"]},
            "material/tags": {"tags_file": "tags.md", "export_only": True},
        }.items():
            plugins[name].update(options)
        plugins["external"] = {"enabled": ["not", "a", "boolean"]}
        config_file = tmp_path / "mkdocs.yml"
        config_file.write_text(_minimal_yaml(plugins=plugins))

        configured = parse_config(str(config_file))

        for key in (
            "plugins",
            "plugins_hash",
            "markdown_extensions",
            "mdx_configs",
            "mdx_configs_hash",
            "watched_files",
        ):
            assert configured[key] == baseline[key]

    @pytest.mark.parametrize(
        "entry",
        ["meta", {"meta": None}, "material/meta", {"material/meta": None}],
    )
    def test_meta_presence_enables_defaults(
        self, tmp_path: Path, entry: object
    ) -> None:
        config = self._parse_yaml(tmp_path, plugins=[entry])
        assert config["plugins"]["meta"]["config"] == {
            "enabled": True,
            "meta_file": ".meta.yml",
        }

    def test_material_meta_plugin_is_normalized(self, tmp_path: Path) -> None:
        config = self._parse_yaml(
            tmp_path,
            plugins={"material/meta": {"meta_file": "defaults.yml"}},
        )
        assert "material/meta" not in config["plugins"]
        assert config["plugins"]["meta"]["config"] == {
            "enabled": True,
            "meta_file": "defaults.yml",
        }
        assert config["plugins_hash"] == cfg_module._hash(config["plugins"])

    def test_material_blog_instances_preserve_order_and_aliases(
        self, tmp_path: Path
    ) -> None:
        config = self._parse_yaml(
            tmp_path,
            plugins=[
                {"material/blog": {"blog_dir": "journal"}},
                {"blog": {"blog_dir": "news"}},
            ],
        )
        assert config["plugins"]["blogs"] == {
            "config": [
                {"name": "blog", "config": {"blog_dir": "journal"}},
                {"name": "blog", "config": {"blog_dir": "news"}},
            ]
        }

    def test_material_offline_alias_is_normalized(self, tmp_path: Path) -> None:
        config = self._parse_yaml(tmp_path, plugins=["material/offline"])
        assert "material/offline" not in config["plugins"]
        assert config["plugins"]["offline"]["config"]["enabled"] is True
        assert config["use_directory_urls"] is False

    @pytest.mark.parametrize(
        ("name", "canonical"),
        [
            ("material/meta", "meta"),
            ("redirects", "redirects"),
            ("minify", "minify"),
            ("literate-nav", "literate-nav"),
            ("awesome-nav", "awesome-nav"),
        ],
    )
    def test_native_plugin_configuration_must_be_a_mapping(
        self, tmp_path: Path, name: str, canonical: str
    ) -> None:
        with pytest.raises(
            cfg_module.ConfigurationError,
            match=rf"{canonical} configuration must be a mapping",
        ):
            self._parse_yaml(tmp_path, plugins={name: []})

    def test_redirects_plugin_is_normalized(self, tmp_path: Path) -> None:
        config = self._parse_yaml(
            tmp_path,
            plugins={"redirects": {"redirect_maps": {"old.md": "new.md"}}},
        )
        assert config["plugins"]["redirects"]["config"] == {
            "enabled": True,
            "redirect_maps": {"old.md": "new.md"},
        }

    def test_redirects_plugin_is_disabled_by_default(
        self, tmp_path: Path
    ) -> None:
        config = self._parse_yaml(tmp_path, plugins=[])
        assert config["plugins"]["redirects"]["config"] == {
            "enabled": False,
            "redirect_maps": {},
        }

    @pytest.mark.parametrize("entry", ["literate-nav", {"literate-nav": None}])
    def test_literate_nav_presence_enables_defaults(
        self, tmp_path: Path, entry: object
    ) -> None:
        config = self._parse_yaml(tmp_path, plugins=[entry])
        plugin = config["plugins"]["literate_nav"]["config"]
        assert plugin == {
            "enabled": True,
            "nav_file": "SUMMARY.md",
            "implicit_index": False,
            "tab_length": 4,
            "markdown_extensions": [],
            "mdx_configs": {},
        }

    def test_literate_nav_is_disabled_when_absent(self, tmp_path: Path) -> None:
        config = self._parse_yaml(tmp_path, plugins=[])
        assert config["plugins"]["literate_nav"]["config"]["enabled"] is False

    def test_literate_nav_normalizes_local_markdown_extensions(
        self, tmp_path: Path
    ) -> None:
        config = self._parse_yaml(
            tmp_path,
            plugins={
                "literate-nav": {
                    "nav_file": "NAV.md",
                    "implicit_index": True,
                    "tab_length": 2,
                    "markdown_extensions": [
                        "abbr",
                        {"toc": {"permalink": False}},
                    ],
                }
            },
        )
        plugin = config["plugins"]["literate_nav"]["config"]
        assert plugin["nav_file"] == "NAV.md"
        assert plugin["implicit_index"] is True
        assert plugin["tab_length"] == 2
        assert plugin["markdown_extensions"] == ["abbr", "toc"]
        assert plugin["mdx_configs"] == {
            "abbr": {},
            "toc": {"permalink": False},
        }

    @pytest.mark.parametrize("entry", ["awesome-nav", {"awesome-nav": None}])
    def test_awesome_nav_presence_enables_defaults(
        self, tmp_path: Path, entry: object
    ) -> None:
        config = self._parse_yaml(tmp_path, plugins=[entry])
        assert config["plugins"]["awesome_nav"]["config"] == {
            "enabled": True,
            "filename": ".nav.yml",
            "logs": {
                "nav_override": None,
                "root_title": None,
                "root_hide": None,
                "no_matches": None,
            },
        }

    def test_awesome_nav_is_disabled_when_absent(self, tmp_path: Path) -> None:
        plugin = self._parse_yaml(tmp_path, plugins=[])["plugins"]
        assert plugin["awesome_nav"]["config"]["enabled"] is False

    def test_awesome_nav_normalizes_filename_and_logs(
        self, tmp_path: Path
    ) -> None:
        config = self._parse_yaml(
            tmp_path,
            plugins={
                "awesome-nav": {
                    "filename": "awesome.yml",
                    "logs": {"no_matches": "error"},
                }
            },
        )
        plugin = config["plugins"]["awesome_nav"]["config"]
        assert plugin["filename"] == "awesome.yml"
        assert plugin["logs"]["no_matches"] == "error"
        assert plugin["logs"]["root_title"] is None

    @pytest.mark.parametrize(
        ("plugin", "message"),
        [
            ({"unknown": True}, "unknown awesome-nav option"),
            ({"filename": 42}, "filename must be a non-empty string"),
            ({"filename": ""}, "filename must be a non-empty string"),
            ({"logs": "warning"}, "logs must be a mapping"),
            ({"logs": {"unknown": "info"}}, "unknown awesome-nav log"),
            (
                {"logs": {"no_matches": "debug"}},
                "must be info, warning or error",
            ),
        ],
    )
    def test_awesome_nav_rejects_invalid_plugin_options(
        self, tmp_path: Path, plugin: object, message: str
    ) -> None:
        with pytest.raises(cfg_module.ConfigurationError, match=message):
            self._parse_yaml(tmp_path, plugins={"awesome-nav": plugin})

    def test_minify_plugin_is_normalized(self, tmp_path: Path) -> None:
        config = self._parse_yaml(
            tmp_path,
            plugins={
                "minify": {
                    "minify_html": True,
                    "minify_inline_js": True,
                    "js_files": "assets/app.js",
                    "css_files": ["assets/app.css"],
                    "htmlmin_opts": {
                        "remove_comments": True,
                        "pre_tags": ["pre", "textarea", "code"],
                    },
                }
            },
        )
        assert config["plugins"]["minify"]["config"] == {
            "enabled": True,
            "minify_html": True,
            "minify_js": False,
            "minify_css": False,
            "minify_inline_js": True,
            "minify_inline_css": False,
            "js_files": ["assets/app.js"],
            "css_files": ["assets/app.css"],
            "htmlmin_opts": {
                "remove_comments": True,
                "remove_empty_space": False,
                "remove_all_empty_space": False,
                "reduce_empty_attributes": True,
                "reduce_boolean_attributes": False,
                "remove_optional_attribute_quotes": True,
                "convert_charrefs": True,
                "keep_pre": False,
                "pre_tags": ["pre", "textarea", "code"],
                "pre_attr": "pre",
            },
            "cache_safe": False,
        }

    def test_minify_plugin_is_disabled_by_default(self, tmp_path: Path) -> None:
        config = self._parse_yaml(tmp_path, plugins=[])
        plugin = config["plugins"]["minify"]["config"]
        assert plugin["enabled"] is False
        assert plugin["minify_html"] is False
        assert plugin["htmlmin_opts"]["pre_tags"] == ["pre", "textarea"]

    def test_tags_plugin_instances_are_preserved_for_rust_normalization(
        self, tmp_path: Path
    ) -> None:
        config = self._parse_yaml(
            tmp_path,
            plugins=[
                {"tags": {"listings_directive": "$tags"}},
                {
                    "material/tags": {
                        "filters": {"include": ["private/**"]},
                        "tags_name_property": "labels",
                    }
                },
            ],
        )
        instances = config["plugins"]["tags"]["config"]
        assert [instance["name"] for instance in instances] == [
            "tags",
            "tags",
        ]
        assert instances[0]["config"]["listings_directive"] == "$tags"
        assert instances[1]["config"]["filters"] == {"include": ["private/**"]}
        assert instances[1]["config"]["tags_name_property"] == "labels"
        assert "tags_slugify" not in instances[0]["config"]

    def test_mike_plugin_defaults_with_versioned_build(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("MIKE_DOCS_VERSION", "0.3")
        config = self._parse_yaml(
            tmp_path,
            site_url="https://example.com",
            plugins=["mike"],
        )
        assert config["site_url"] == "https://example.com/0.3"
        assert config["plugins"]["mike"]["config"] == {
            "alias_type": "symlink",
            "redirect_template": None,
            "deploy_prefix": "",
            "canonical_version": None,
            "version_selector": True,
        }

    def test_disabled_mike_does_not_adjust_versioned_site_url(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        # A disabled plugin must stay inactive even during a mike deployment.
        monkeypatch.setenv("MIKE_DOCS_VERSION", "0.3")

        config = self._parse_yaml(
            tmp_path,
            site_url="https://example.com/docs/",
            plugins={"mike": {"enabled": False, "version_selector": False}},
        )

        assert config["site_url"] == "https://example.com/docs/"
        assert "mike" not in config["plugins"]

    def test_glightbox_adds_extension_and_forwards_config(
        self, tmp_path: Path
    ) -> None:
        config = self._parse_yaml(
            tmp_path,
            plugins={"glightbox": {"width": "80%", "slide_effect": "fade"}},
        )
        assert GlightboxExtension.name in config["markdown_extensions"]
        assert config["mdx_configs"][GlightboxExtension.name] == {
            "width": "80%"
        }

    @pytest.mark.parametrize(
        ("plugin", "section", "other"),
        [
            ("mkdocs-video", "video", "audio"),
            ("mkdocs-audio", "audio", "video"),
        ],
    )
    def test_media_plugin_enables_only_its_section(
        self, tmp_path: Path, plugin: str, section: str, other: str
    ) -> None:
        config = self._parse_yaml(
            tmp_path, plugins={plugin: {"mark": "custom"}}
        )

        assert config["markdown_extensions"].count(MediaExtension.name) == 1
        media = config["mdx_configs"][MediaExtension.name]
        assert media[section] == {"enabled": True, "mark": "custom"}
        assert media[other] == {"enabled": False}

    def test_both_media_plugins_share_one_extension(
        self, tmp_path: Path
    ) -> None:
        config = self._parse_yaml(
            tmp_path,
            plugins=[
                {"mkdocs-video": {"is_video": True}},
                {"mkdocs-audio": {"audio_loop": True}},
            ],
        )

        assert config["markdown_extensions"].count(MediaExtension.name) == 1
        media = config["mdx_configs"][MediaExtension.name]
        assert media["order"] == ["video", "audio"]
        assert media["video"] == {"enabled": True, "is_video": True}
        assert media["audio"] == {"enabled": True, "audio_loop": True}

    def test_media_extension_settings_override_plugin_defaults(
        self, tmp_path: Path
    ) -> None:
        config = self._parse_yaml(
            tmp_path,
            markdown_extensions={
                MediaExtension.name: {
                    "video": {"enabled": False, "mark": "direct"},
                    "audio": {"enabled": True},
                }
            },
            plugins={"mkdocs-video": {"mark": "plugin", "video_loop": True}},
        )

        assert config["markdown_extensions"].count(MediaExtension.name) == 1
        media = config["mdx_configs"][MediaExtension.name]
        assert media["video"] == {
            "enabled": False,
            "mark": "direct",
            "video_loop": True,
        }
        assert media["audio"] == {"enabled": True}

    def test_disabled_media_plugin_does_not_enable_other_section(
        self, tmp_path: Path
    ) -> None:
        config = self._parse_yaml(
            tmp_path, plugins={"mkdocs-video": {"enabled": False}}
        )
        media = config["mdx_configs"][MediaExtension.name]
        assert media == {
            "video": {"enabled": False},
            "audio": {"enabled": False},
        }

    @pytest.mark.parametrize(
        ("plugin", "options"),
        [
            (
                "callouts",
                {
                    "aliases": False,
                    "breakless_lists": False,
                    "title_from_first_bold": True,
                },
            ),
            ("gh-admonitions", {}),
        ],
    )
    def test_callout_plugins_enable_quotes_callouts(
        self, tmp_path: Path, plugin: str, options: dict[str, Any]
    ) -> None:
        # Plugin configuration enables callouts on an existing quotes extension.
        config = self._parse_yaml(
            tmp_path,
            markdown_extensions=[{"pymdownx.quotes": {"callouts": False}}],
            plugins={plugin: options},
        )

        assert config["markdown_extensions"].count("pymdownx.quotes") == 1
        assert config["mdx_configs"]["pymdownx.quotes"] == {"callouts": True}
        assert config["plugins"][plugin]["config"] == {}

    @pytest.mark.parametrize("plugin", ["callouts", "gh-admonitions"])
    def test_disabled_callout_plugins_do_not_enable_quotes(
        self, tmp_path: Path, plugin: str
    ) -> None:
        config = self._parse_yaml(
            tmp_path, plugins={plugin: {"enabled": False}}
        )

        assert "pymdownx.quotes" not in config["markdown_extensions"]

    @pytest.mark.parametrize(
        ("callouts_enabled", "gh_admonitions_enabled"),
        [(True, True), (False, True), (True, False)],
    )
    def test_callout_plugins_share_quotes_extension(
        self,
        tmp_path: Path,
        callouts_enabled: bool,
        gh_admonitions_enabled: bool,
    ) -> None:
        # Either enabled plugin must suffice when both entries are present.
        config = self._parse_yaml(
            tmp_path,
            plugins={
                "callouts": {"enabled": callouts_enabled},
                "gh-admonitions": {"enabled": gh_admonitions_enabled},
            },
        )

        assert config["markdown_extensions"].count("pymdownx.quotes") == 1
        assert config["mdx_configs"]["pymdownx.quotes"] == {"callouts": True}

    def test_macros_plugin_shimmed(self, tmp_path: Path) -> None:
        config = self._parse_yaml(tmp_path, plugins={"macros": {}})
        assert MacrosExtension.name in config["markdown_extensions"]

    @pytest.mark.parametrize("enabled", [False, True])
    def test_macros_watch_local_module_and_default_include_directory(
        self, tmp_path: Path, enabled: bool
    ) -> None:
        config_file = _write_mkdocs_config(
            tmp_path,
            _minimal_yaml(
                plugins={
                    "macros": {
                        "enabled": enabled,
                        "module_name": "custom_macros",
                    }
                }
            ),
        )
        template = tmp_path / "docs" / "fragment.j2"
        template.write_text("Included text", encoding="utf-8")
        module = tmp_path / "custom_macros.py"
        module.write_text("def define_env(env):\n    pass\n", encoding="utf-8")

        config = parse_config(str(config_file))

        # Macro dependencies are watched only while the extension is enabled.
        watched = {path for path, _ in config["watched_files"]}
        assert watched == ({str(module), str(template)} if enabled else set())

    @pytest.mark.parametrize("enabled", [False, True])
    def test_macros_report_missing_installed_modules_during_configuration(
        self, tmp_path: Path, enabled: bool
    ) -> None:
        options = {
            "enabled": enabled,
            "modules": ["unavailable_config_macros_pluglet"],
            "render_by_default": False,
        }

        # Imports are checked even when pages must opt in to rendering.
        if enabled:
            with pytest.raises(
                ModuleNotFoundError, match="unavailable_config_macros_pluglet"
            ):
                self._parse_yaml(tmp_path, plugins={"macros": options})
        else:
            config = self._parse_yaml(tmp_path, plugins={"macros": options})

            assert MacrosExtension.name not in config["markdown_extensions"]

    @pytest.mark.parametrize(
        ("option", "value"),
        [("force_render_paths", "guides/\n!guides/drafts/"), ("verbose", True)],
    )
    def test_macros_settings_forwarded_and_hashed(
        self, tmp_path: Path, option: str, value: str | bool
    ) -> None:
        baseline = self._parse_yaml(tmp_path, plugins={"macros": {}})
        config_file = tmp_path / "mkdocs.yml"
        config_file.write_text(
            _minimal_yaml(plugins={"macros": {option: value}})
        )
        configured = parse_config(str(config_file))

        assert configured["mdx_configs"][MacrosExtension.name][option] == value
        assert configured["plugins_hash"] != baseline["plugins_hash"]

    def test_table_reader_plugin_shimmed(self, tmp_path: Path) -> None:
        config = self._parse_yaml(tmp_path, plugins={"table-reader": {}})
        assert TableReaderExtension.name in config["markdown_extensions"]
        assert MacrosExtension.name not in config["markdown_extensions"]
        assert config["mdx_configs"][TableReaderExtension.name] == {}

    def test_table_reader_options_forwarded(self, tmp_path: Path) -> None:
        plugin = {
            "data_path": "tables",
            "allow_missing_files": True,
            "select_readers": ["read_csv", "read_raw"],
        }
        config = self._parse_yaml(tmp_path, plugins={"table-reader": plugin})
        assert config["mdx_configs"][TableReaderExtension.name] == plugin

    def test_table_reader_shimmed_from_zensical_toml(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "docs").mkdir()
        config_file = tmp_path / "zensical.toml"
        config_file.write_text(
            "[project]\n"
            'site_name = "Test Site"\n'
            "[project.plugins.table-reader]\n"
            'data_path = "tables"\n'
            "allow_missing_files = true\n"
            'select_readers = ["read_csv", "read_raw"]\n',
            encoding="utf-8",
        )
        config = parse_config(str(config_file))
        assert TableReaderExtension.name in config["markdown_extensions"]
        assert config["plugins"]["table-reader"]["config"] == {
            "data_path": "tables",
            "allow_missing_files": True,
            "select_readers": ["read_csv", "read_raw"],
        }

    def test_disabled_table_reader_not_added(self, tmp_path: Path) -> None:
        config = self._parse_yaml(
            tmp_path, plugins={"table-reader": {"enabled": False}}
        )
        assert TableReaderExtension.name not in config["markdown_extensions"]
        assert MacrosExtension.name not in config["markdown_extensions"]

    def test_table_reader_reuses_macros_extension(self, tmp_path: Path) -> None:
        config = self._parse_yaml(
            tmp_path,
            plugins={"macros": {}, "table-reader": {}},
        )
        assert MacrosExtension.name in config["markdown_extensions"]
        assert TableReaderExtension.name not in config["markdown_extensions"]

    def test_table_reader_data_path_outside_project_rejected(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(
            ConfigurationError,
            match="data_path must be within project root",
        ):
            self._parse_yaml(
                tmp_path,
                plugins={"table-reader": {"data_path": "../tables"}},
            )

    def test_autorefs_standalone(self, tmp_path: Path) -> None:
        options = {
            "resolve_closest": True,
            "link_titles": "external",
            "strip_title_tags": False,
        }
        config = self._parse_yaml(tmp_path, plugins={"autorefs": options})
        assert AutorefsExtension.name in config["markdown_extensions"]
        assert config["plugins"]["autorefs"]["config"] == options

    @pytest.mark.parametrize(
        ("option", "value"),
        [
            ("resolve_closest", True),
            ("link_titles", False),
            ("strip_title_tags", True),
        ],
    )
    def test_autorefs_settings_affect_rebuild_hash(
        self, tmp_path: Path, option: str, value: bool
    ) -> None:
        baseline = self._parse_yaml(tmp_path, plugins={"autorefs": {}})
        config_file = tmp_path / "mkdocs.yml"
        config_file.write_text(
            _minimal_yaml(plugins={"autorefs": {option: value}})
        )
        configured = parse_config(str(config_file))
        assert configured["plugins_hash"] != baseline["plugins_hash"]

    def test_autorefs_disabled_not_added(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr("zensical.config.find_spec", lambda _name: True)
        config = self._parse_yaml(
            tmp_path,
            plugins={
                "autorefs": {"enabled": False},
                "mkdocstrings": {"enabled": True},
            },
        )
        assert AutorefsExtension.name not in config["markdown_extensions"]

    def test_mkdocstrings_disabled_neither_added(self, tmp_path: Path) -> None:
        config = self._parse_yaml(
            tmp_path, plugins={"mkdocstrings": {"enabled": False}}
        )
        assert AutorefsExtension.name not in config["markdown_extensions"]
        assert MkdocstringsExtension.name not in config["markdown_extensions"]

    def test_mkdocstrings_disabled_extension_is_not_added(
        self, tmp_path: Path
    ) -> None:
        config = self._parse_yaml(
            tmp_path,
            markdown_extensions=[
                {MkdocstringsExtension.name: {"enabled": False}}
            ],
        )
        assert AutorefsExtension.name not in config["markdown_extensions"]
        assert MkdocstringsExtension.name not in config["markdown_extensions"]

    @pytest.mark.parametrize("options", [{}, {"backlinks": False}])
    def test_mkdocstrings_without_backlinks_does_not_record(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        options: dict[str, object],
    ) -> None:
        monkeypatch.setattr("zensical.config.find_spec", lambda _name: True)
        config = self._parse_yaml(
            tmp_path,
            plugins={
                "mkdocstrings": {"handlers": {"python": {"options": options}}}
            },
        )

        assert AutorefsExtension.name in config["markdown_extensions"]
        assert MkdocstringsExtension.name in config["markdown_extensions"]
        assert not config["mdx_configs"][AutorefsExtension.name][
            "record_backlinks"
        ]

    def test_disabled_autorefs_extension_stays_disabled_with_backlinks(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Mkdocstrings must not reactivate an explicitly disabled extension."""
        monkeypatch.setattr("zensical.config.find_spec", lambda _name: True)
        config = self._parse_yaml(
            tmp_path,
            markdown_extensions=[{AutorefsExtension.name: {"enabled": False}}],
            plugins={
                "mkdocstrings": {
                    "handlers": {"python": {"options": {"backlinks": "tree"}}}
                }
            },
        )

        assert AutorefsExtension.name not in config["markdown_extensions"]
        assert not config["mdx_configs"][AutorefsExtension.name].get(
            "record_backlinks", False
        )

    @pytest.mark.parametrize(
        ("config_key", "name"),
        [
            pytest.param("plugins", "mkdocstrings", id="plugin"),
            pytest.param(
                "markdown_extensions",
                MkdocstringsExtension.name,
                id="extension",
            ),
        ],
    )
    @pytest.mark.parametrize("backlinks", ["flat", "tree", False])
    def test_mkdocstrings_backlinks_control_collection(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        config_key: str,
        name: str,
        backlinks: str | bool,
    ) -> None:
        monkeypatch.setattr("zensical.config.find_spec", lambda _name: True)
        options = {"backlinks": backlinks}
        settings = {"handlers": {"python": {"options": options}}}
        configuration = {config_key: {name: settings}}

        config = self._parse_yaml(tmp_path, **configuration)

        # Preserve the rendering mode and collect backlinks only when enabled.
        assert config["mdx_configs"][MkdocstringsExtension.name] == settings
        assert AutorefsExtension.name in config["markdown_extensions"]
        autorefs = config["mdx_configs"][AutorefsExtension.name]
        assert autorefs["record_backlinks"] is (backlinks is not False)

    @pytest.mark.parametrize("value", [True, False, None])
    def test_mkdocstrings_inventory_setting_forwarded_and_hashed(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        value: bool | None,
    ) -> None:
        monkeypatch.setattr("zensical.config.find_spec", lambda _name: True)
        baseline = self._parse_yaml(tmp_path, plugins={"mkdocstrings": {}})
        config_file = tmp_path / "mkdocs.yml"
        config_file.write_text(
            _minimal_yaml(plugins={"mkdocstrings": {"enable_inventory": value}})
        )
        configured = parse_config(str(config_file))
        assert (
            configured["mdx_configs"][MkdocstringsExtension.name][
                "enable_inventory"
            ]
            is value
        )
        assert configured["plugins_hash"] != baseline["plugins_hash"]

    def test_mkdocstrings_not_installed_raises(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        monkeypatch.setattr("zensical.config.find_spec", lambda _name: None)
        yaml_str = _minimal_yaml(plugins={"mkdocstrings": {}})
        config_file = _write_mkdocs_config(tmp_path, yaml_str)
        with pytest.raises(ConfigurationError):
            parse_mkdocs_config(str(config_file))


# ---------------------------------------------------------------------------
# Getting theme information
# ---------------------------------------------------------------------------


class TestGetThemeDir:
    """Test theme directory resolution."""

    def test_builtin_theme_dir_exists(self) -> None:
        assert Path(get_builtin_theme_dir()).exists()

    def test_get_theme_dir_material(self) -> None:
        assert get_theme_dir("material") == get_builtin_theme_dir()

    def test_get_theme_dir_zensical(self) -> None:
        assert get_theme_dir("zensical") == get_builtin_theme_dir()

    def test_get_theme_dir_unknown_raises(self) -> None:
        with pytest.raises(ConfigurationError):
            get_theme_dir("definitely-not-a-real-theme-xyzzy")

    @pytest.mark.skipif(
        os.name != "nt",
        reason="Windows-specific path normalization",
    )
    def test_custom_theme_dir_normalizes_posix_separators(
        self, tmp_path: Path
    ) -> None:
        custom_dir = tmp_path / "a" / "overrides"
        custom_dir.mkdir(parents=True)

        theme_dir = cfg_module.get_custom_theme_dir(
            "a/overrides", str(tmp_path / "mkdocs.yml")
        )

        assert theme_dir.endswith(r"a\overrides")
        assert theme_dir == str(custom_dir)


@pytest.mark.parametrize("setting", ["site_url", "repo_url"])
@pytest.mark.parametrize(
    "value", ["relative/path", "//example.org/path", "https:path"]
)
def test_project_urls_require_scheme_and_host(
    tmp_path: Path,
    setting: str,
    value: str,
) -> None:
    config_file = _write_toml_config(tmp_path, **{setting: value})

    with pytest.raises(ConfigurationError, match="scheme and host"):
        parse_config(str(config_file))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (
            "https://example.org/base?key=value#part",
            "https://example.org/base/?key=value#part",
        ),
        ("https://example.org", "https://example.org/"),
        ("", ""),
    ],
)
def test_site_url_directory_path(
    tmp_path: Path,
    value: str,
    expected: str,
) -> None:
    config_file = _write_toml_config(tmp_path, site_url=value)

    config = parse_config(str(config_file))

    assert config["site_url"] == expected


@pytest.mark.parametrize(
    ("repo_url", "name", "edit_uri"),
    [
        ("https://gitlab.com/team/repo", "GitLab", "edit/master/docs"),
        ("https://github.com:443/team/repo", "Github", None),
        ("https://user@github.com/team/repo", "User@Github", None),
    ],
)
def test_repository_defaults_use_complete_netloc(
    tmp_path: Path,
    repo_url: str,
    name: str,
    edit_uri: str | None,
) -> None:
    config_file = _write_toml_config(tmp_path, repo_url=repo_url)

    config = parse_config(str(config_file))

    assert config["repo_name"] == name
    assert config["edit_uri"] == edit_uri


@pytest.mark.parametrize(
    "docs_dir", ["docs", "docs/zensical", "docs/zensical/reference"]
)
@pytest.mark.parametrize(
    ("host", "edit_prefix"),
    [
        ("github.com", "edit/master"),
        ("gitlab.com", "edit/master"),
        ("bitbucket.org", "src/default"),
    ],
)
def test_default_edit_uri_uses_url_path_separators(
    tmp_path: Path, docs_dir: str, host: str, edit_prefix: str
) -> None:
    # Nested source directories are used to expose native Windows separators.
    (tmp_path / docs_dir).mkdir(parents=True)
    config_file = _write_toml_config(
        tmp_path, docs_dir=docs_dir, repo_url=f"https://{host}/team/repo"
    )

    config = parse_config(str(config_file))

    # Forward slashes must be used in the default edit URI on every platform.
    assert config["edit_uri"] == f"{edit_prefix}/{docs_dir}"


@pytest.mark.parametrize(
    "setting",
    [
        "nav",
        "plugins",
        "markdown_extensions",
        "watch",
        "extra_css",
        "extra_javascript",
        "extra_templates",
    ],
)
@pytest.mark.parametrize("child", [[], ["child"]])
def test_inheritance_replaces_lists(
    tmp_path: Path,
    setting: str,
    child: list,
) -> None:
    # Parent entries must be replaced, including by an explicitly empty list.
    parent = tmp_path / "parent.yml"
    parent.write_text(
        yaml.dump(
            {
                setting: ["parent"],
                "theme": {"features": ["parent"], "language": "en"},
            }
        )
    )
    config_file = tmp_path / "mkdocs.yml"
    config_file.write_text(
        yaml.dump(
            {
                "INHERIT": "parent.yml",
                setting: child,
                "theme": {"features": []},
            }
        )
    )

    with config_file.open() as source:
        parsed = cfg_module._yaml_load(source)

    assert parsed[setting] == child
    assert parsed["theme"] == {"features": [], "language": "en"}


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("strict", "false"),
        ("use_directory_urls", "false"),
        ("strict", 1),
        ("site_name", 42),
        ("site_description", 42),
        ("watch", "src"),
        ("extra_css", "a.css"),
        ("extra_javascript", "a.js"),
        ("extra_templates", "a.html"),
        ("extra", []),
        ("repo_name", 42),
        ("docs_dir", 42),
        ("nav", False),
        ("nav", 0),
        ("nav", ""),
        ("site_name", None),
        ("theme", False),
    ],
)
def test_core_setting_types_are_validated(
    tmp_path: Path,
    setting: str,
    value: Any,
) -> None:
    config_file = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(**{setting: value}),
    )

    with pytest.raises(ConfigurationError, match=setting):
        parse_config(str(config_file))


def test_unknown_core_setting_warns(tmp_path: Path) -> None:
    config_file = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(site_descripton="typo"),
    )

    with pytest.warns(UserWarning, match="site_descripton"):
        parsed = parse_config(str(config_file))

    assert parsed["config_warnings"] == [
        "Unrecognised configuration name: 'site_descripton'",
    ]


def test_unknown_core_setting_fails_strict_validation(tmp_path: Path) -> None:
    config_file = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(site_descripton="typo", strict=True),
    )

    with (
        pytest.warns(UserWarning, match="site_descripton"),
        pytest.raises(ConfigurationError, match="strict mode"),
    ):
        parse_config(str(config_file))


def test_recognized_unsupported_core_settings_remain_silent(
    tmp_path: Path,
) -> None:
    config_file = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(
            hooks=["missing.py"],
            google_analytics=["id", "host"],
            pages=[],
            strict=True,
        ),
    )

    parsed = parse_config(str(config_file))

    assert parsed["config_warnings"] == []


def test_null_theme_and_navigation_use_defaults(tmp_path: Path) -> None:
    config_file = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(theme=None, nav=None),
    )

    parsed = parse_config(str(config_file))
    config_file.write_text("site_name: Test\n")
    default = parse_config(str(config_file))

    assert parsed["nav"] == []
    assert parsed["theme"] == default["theme"]
    assert parsed["theme_dirs"] == default["theme_dirs"]


def test_material_aliases_preserve_literal_configuration(
    tmp_path: Path,
) -> None:
    config_file = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(
            site_name="materialx",
            extra_css=["materialx.css"],
            extra={
                "path": "material.extensions/data",
                "materialx": "materialx",
            },
        ),
    )

    parsed = parse_config(str(config_file))

    assert parsed["site_name"] == "materialx"
    assert parsed["extra"]["path"] == "material.extensions/data"
    assert parsed["extra"]["materialx"] == "materialx"
    assert parsed["extra_css"] == ["materialx.css"]


@pytest.mark.parametrize("namespace", ["material.extensions", "materialx"])
def test_material_python_reference_aliases(
    tmp_path: Path,
    namespace: str,
) -> None:
    config_file = _write_mkdocs_config(
        tmp_path,
        "site_name: Test\nmarkdown_extensions:\n  - pymdownx.emoji:\n"
        f"      emoji_generator: !!python/name:{namespace}.emoji.to_svg\n",
    )

    parsed = parse_config(str(config_file))

    emoji = parsed["mdx_configs"]["pymdownx.emoji"]
    assert emoji["emoji_generator"] is cfg_module.to_svg


@pytest.mark.parametrize("namespace", ["material.extensions", "materialx"])
def test_material_extension_name_aliases(namespace: str) -> None:
    extensions, configs = cfg_module._convert_markdown_extensions(
        [{f"{namespace}.emoji": {}}],
    )

    assert "zensical.extensions.emoji" in extensions
    assert configs["zensical.extensions.emoji"] == {}


@pytest.mark.parametrize("options", [None, False, 0, "", [], {}])
def test_empty_extension_options_are_accepted(options: Any) -> None:
    extensions, configs = cfg_module._convert_markdown_extensions(
        [{"abbr": options}],
    )

    assert "abbr" in extensions
    assert configs["abbr"] == {}


def test_absolute_docs_directory_has_controlled_error(tmp_path: Path) -> None:
    config_file = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(docs_dir=str(tmp_path / "docs")),
    )

    with pytest.raises(ConfigurationError, match="relative path"):
        parse_config(str(config_file))


@pytest.mark.parametrize(
    ("docs_dir", "site_dir"),
    [("docs", "docs/output"), ("output/docs", "output"), ("same", "same")],
)
@pytest.mark.parametrize("symlink", [False, True])
def test_source_and_output_directories_cannot_overlap(
    tmp_path: Path,
    docs_dir: str,
    site_dir: str,
    symlink: bool,
) -> None:
    # No cleanup is invoked against sources during configuration loading.
    (tmp_path / docs_dir).mkdir(parents=True)
    if symlink:
        (tmp_path / "alias").symlink_to(
            tmp_path / docs_dir,
            target_is_directory=True,
        )
        docs_dir = "alias"
    config_file = tmp_path / "mkdocs.yml"
    config_file.write_text(_minimal_yaml(docs_dir=docs_dir, site_dir=site_dir))

    with pytest.raises(ConfigurationError, match="must be different"):
        parse_config(str(config_file))


def test_missing_watch_path_fails_validation(tmp_path: Path) -> None:
    config_file = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(watch=["missing"]),
    )

    with pytest.raises(ConfigurationError, match="Watch path does not exist"):
        parse_config(str(config_file))


def test_duplicate_singleton_plugin_warns(tmp_path: Path) -> None:
    config_file = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(
            plugins=[
                {"search": {"enabled": True}},
                {"search": {"enabled": False}},
            ]
        ),
    )

    with pytest.warns(UserWarning, match="Plugin 'search'.*multiple times"):
        parsed = parse_config(str(config_file))

    assert len(parsed["config_warnings"]) == 1


def test_duplicate_singleton_plugin_fails_strict_validation(
    tmp_path: Path,
) -> None:
    config_file = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(plugins=["search", "search"], strict=True),
    )

    with (
        pytest.warns(UserWarning, match="specified multiple times"),
        pytest.raises(ConfigurationError, match="specified multiple times"),
    ):
        parse_config(str(config_file))


def test_theme_configuration_keeps_environment_tags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    theme_file = tmp_path / "mkdocs_theme.yml"
    theme_file.write_text("language: !ENV ZENSICAL_TEST_THEME_LANGUAGE\n")
    monkeypatch.setenv("ZENSICAL_TEST_THEME_LANGUAGE", "fr")

    with theme_file.open() as source:
        parsed = cfg_module._yaml_load_theme_config(source)

    assert parsed["language"] == "fr"


def test_root_documentation_directory_keeps_existing_path_policy(
    tmp_path: Path,
) -> None:
    config_file = _write_mkdocs_config(tmp_path, _minimal_yaml(docs_dir="."))

    parsed = parse_config(str(config_file))

    assert parsed["docs_dir"] == "."
    assert parsed["site_dir"] == "site"


def test_static_templates_accumulate_theme_inheritance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = tmp_path / "parent"
    child = tmp_path / "child"
    parent.mkdir()
    child.mkdir()
    (parent / "mkdocs_theme.yml").write_text(
        "static_templates: [parent.html, shared.html]\n"
    )
    (child / "mkdocs_theme.yml").write_text(
        "extends: parent\nstatic_templates: [child.html, shared.html]\n"
    )
    monkeypatch.setattr(cfg_module, "get_theme_dir", lambda name: str(parent))
    config_path = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(
            theme={
                "name": None,
                "custom_dir": "child",
                "static_templates": ["user.html", "shared.html"],
            }
        ),
    )

    config = parse_mkdocs_config(str(config_path))

    assert config["theme"]["static_templates"] == [
        "404.html",
        "sitemap.xml",
        "parent.html",
        "shared.html",
        "child.html",
        "user.html",
    ]


@pytest.mark.parametrize(
    "templates",
    ["page.html", None, [1], {"page.html": True}],
)
def test_invalid_static_templates_are_rejected(
    tmp_path: Path,
    templates: Any,
) -> None:
    config_path = _write_mkdocs_config(
        tmp_path,
        _minimal_yaml(theme={"static_templates": templates}),
    )

    with pytest.raises(
        ConfigurationError,
        match="static_templates must be a list of strings",
    ):
        parse_mkdocs_config(str(config_path))
