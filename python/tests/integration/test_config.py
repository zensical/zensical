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

# Integration tests for config loading: full round-trip via `zensical.build()`.
#
# Each test creates a minimal project in a fresh temp directory and invokes
# `zensical.build()`, which calls `Config::new()` on the Rust side. The
# assertions target the *side-effects* of config loading
# (e.g. theme loading: both config formats, success and error cases).

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

import pytest

import zensical
import zensical.config as cfg_module
from zensical.config import ConfigurationError

if TYPE_CHECKING:
    from pathlib import Path


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


_BUILD_OPTS: dict[str, Any] = {"clean": False, "strict": False}


def _build(config_path: Path) -> None:
    """Invoke `zensical.build()` with standard (non-strict) options."""
    zensical.build(str(config_path), _BUILD_OPTS)


def _make_toml_project(
    tmp_path: Path,
    *,
    toml_extra: str = "",
) -> Path:
    """Scaffold a minimal zensical.toml project and return the config path."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index.md").write_text("# Hello\n", encoding="utf-8")

    config = f'[project]\nsite_name = "Test"\n{toml_extra}\n'
    config_path = tmp_path / "zensical.toml"
    config_path.write_text(config, encoding="utf-8")

    return config_path


def _make_yml_project(
    tmp_path: Path,
    *,
    yml_extra: str = "",
) -> Path:
    """Scaffold a minimal mkdocs.yml project and return the config path."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index.md").write_text("# Hello\n", encoding="utf-8")

    lines = [
        'site_name: "Test"',
        "theme:",
        "  name: material",
    ]
    if yml_extra:
        lines.append(yml_extra)
    config_path = tmp_path / "mkdocs.yml"
    config_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return config_path


def _make_custom_dir(
    tmp_path: Path,
    *,
    mkdocs_theme_yml: str | None = None,
) -> Path:
    """Create an `overrides/` subdirectory for use as `custom_dir`."""
    custom = tmp_path / "overrides"
    custom.mkdir()
    if mkdocs_theme_yml is not None:
        (custom / "mkdocs_theme.yml").write_text(
            mkdocs_theme_yml, encoding="utf-8"
        )
    return custom


def test_symlinked_config_anchors_relative_paths_to_its_target(
    tmp_path: Path,
) -> None:
    """Python and Rust resolve project roots from the same config path."""
    project = tmp_path / "project"
    project.mkdir()
    config = _make_yml_project(project)
    alias_dir = tmp_path / "alias"
    alias_dir.mkdir()
    alias = alias_dir / "mkdocs.yml"
    try:
        alias.symlink_to(config)
    except OSError as error:
        pytest.skip(f"symbolic links unavailable: {error}")

    _build(alias)

    assert (project / "site" / "index.html").is_file()
    assert not (alias_dir / "site").exists()


@pytest.mark.parametrize(
    ("config_name", "watch_path"),
    [
        ("mkdocs.yml", "mkdocs.yml"),
        ("zensical.toml", "zensical.toml"),
        ("mkdocs.yml", "."),
    ],
)
def test_build_with_config_in_watch(
    tmp_path: Path, config_name: str, watch_path: str
) -> None:
    # Include the config directly or through its directory, alongside the docs.
    if config_name == "zensical.toml":
        config_path = _make_toml_project(
            tmp_path, toml_extra=f'watch = ["docs", "{watch_path}"]'
        )
    else:
        config_path = _make_yml_project(
            tmp_path, yml_extra=f'watch: ["docs", "{watch_path}"]'
        )

    zensical.build(str(config_path), {"clean": False, "strict": True})

    # A successful exit must also produce the documentation page.
    assert (tmp_path / "site" / "index.html").is_file()


@pytest.mark.parametrize("toml", [False, True], ids=["yaml", "toml"])
@pytest.mark.parametrize(
    "watch_path", ["extras/page.md", "extras", "docs/index.md", "."]
)
@pytest.mark.parametrize("external_target", [False, True])
def test_build_with_symlinked_page_in_watch(
    tmp_path: Path, toml: bool, watch_path: str, external_target: bool
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    if external_target and watch_path.startswith("extras"):
        watch_path = "../" + watch_path

    config = (
        _make_toml_project(project, toml_extra=f'watch = ["{watch_path}"]')
        if toml
        else _make_yml_project(project, yml_extra=f'watch: ["{watch_path}"]')
    )
    extras = (tmp_path if external_target else project) / "extras"
    extras.mkdir()
    target = extras / "page.md"
    target.write_text("# Symlinked page\n", encoding="utf-8")

    # The watched target is exposed through two independent docs paths.
    (project / "docs" / "index.md").unlink()
    for name in ["index.md", "alias.md"]:
        try:
            (project / "docs" / name).symlink_to(target)
        except OSError as error:
            pytest.skip(f"symbolic links unavailable: {error}")

    _build(config)

    for output in ["index.html", "alias/index.html"]:
        html = (project / "site" / output).read_text(encoding="utf-8")
        assert "Symlinked page" in html


@pytest.mark.parametrize("toml", [False, True], ids=["yaml", "toml"])
@pytest.mark.parametrize("watch_path", ["extras", "extras/guide"])
def test_build_with_symlinked_directory_in_watch(
    tmp_path: Path, toml: bool, watch_path: str
) -> None:
    config = (
        _make_toml_project(tmp_path, toml_extra=f'watch = ["{watch_path}"]')
        if toml
        else _make_yml_project(tmp_path, yml_extra=f'watch: ["{watch_path}"]')
    )
    target = tmp_path / "extras" / "guide"
    target.mkdir(parents=True)
    pages = [("detail.md", "Detail page"), ("index.md", "Guide page")]
    for name, title in pages:
        (target / name).write_text(f"# {title}\n", encoding="utf-8")

    try:
        (tmp_path / "docs" / "guide").symlink_to(
            target, target_is_directory=True
        )
    except OSError as error:
        pytest.skip(f"symbolic links unavailable: {error}")

    _build(config)

    assert (tmp_path / "site" / "index.html").is_file()
    for name, title in pages:
        output = (
            "guide/index.html"
            if name == "index.md"
            else "guide/detail/index.html"
        )
        html = (tmp_path / "site" / output).read_text(encoding="utf-8")
        assert title in html


@pytest.mark.parametrize("toml", [False, True], ids=["yaml", "toml"])
@pytest.mark.parametrize("dependencies", ["macros", "watch", "both"])
def test_build_ignores_dangling_symlinks_in_watched_directories(
    tmp_path: Path, toml: bool, dependencies: str
) -> None:
    if toml:
        options = 'watch = ["docs"]\n' if dependencies != "macros" else ""
        if dependencies != "watch":
            options += "[project.plugins.macros]\n"
        config = _make_toml_project(tmp_path, toml_extra=options)
    else:
        options = "watch: [docs]\n" if dependencies != "macros" else ""
        if dependencies != "watch":
            options += "plugins: [macros]\n"
        config = _make_yml_project(tmp_path, yml_extra=options)

    # A dangling link is ignored while the existing page is still rendered.
    try:
        (tmp_path / "docs" / "broken.md").symlink_to("missing.md")
    except OSError as error:
        pytest.skip(f"symbolic links unavailable: {error}")

    _build(config)

    html = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert "Hello" in html
    assert not (tmp_path / "site" / "broken").exists()


@pytest.mark.parametrize("config_format", ["yaml", "toml"])
@pytest.mark.parametrize(
    ("enabled", "version_selector", "expected"),
    [
        (None, None, True),
        (None, True, True),
        (None, False, False),
        (True, False, False),
        (False, False, True),
    ],
)
def test_mike_version_selector_controls_theme_configuration(
    tmp_path: Path,
    config_format: str,
    enabled: bool | None,
    version_selector: bool | None,
    expected: bool,
) -> None:
    # Only an active mike plugin can disable the theme's version selector.
    value = "" if version_selector is None else str(version_selector).lower()
    if config_format == "yaml":
        mike = (
            "  mike: {}"
            if not value
            else f"  mike:\n    version_selector: {value}"
        )
        if enabled is not None:
            mike += f"\n    enabled: {str(enabled).lower()}"
        config = _make_yml_project(
            tmp_path,
            yml_extra=(
                f"extra:\n  version:\n    provider: mike\nplugins:\n{mike}"
            ),
        )
    else:
        option = "" if not value else f"\nversion_selector = {value}"
        if enabled is not None:
            option += f"\nenabled = {str(enabled).lower()}"
        config = _make_toml_project(
            tmp_path,
            toml_extra=(
                '[project.extra.version]\nprovider = "mike"\n'
                f"[project.plugins.mike]{option}"
            ),
        )

    _build(config)

    html = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    match = re.search(
        r'<script id="__config" type="application/json">(.*?)</script>', html
    )
    assert match is not None
    settings = json.loads(match.group(1))
    expected_version = {"provider": "mike"} if expected else None
    assert settings["version"] == expected_version


def test_navigation_title_precedes_metadata_and_heading(tmp_path: Path) -> None:
    """Configured titles have the same highest precedence as in MkDocs."""
    config = _make_yml_project(
        tmp_path,
        yml_extra=(
            "  custom_dir: overrides\nnav:\n  - Configured title: index.md"
        ),
    )
    (tmp_path / "docs" / "index.md").write_text(
        "---\ntitle: Metadata title\n---\n\n# Heading title\n",
        encoding="utf-8",
    )
    custom = _make_custom_dir(tmp_path)
    (custom / "main.html").write_text("{{ page.title }}", encoding="utf-8")

    _build(config)

    assert (tmp_path / "site" / "index.html").read_text() == "Configured title"


@pytest.mark.parametrize("toml", [False, True], ids=["yaml", "toml"])
@pytest.mark.parametrize(
    ("reference", "expected", "resolved"),
    [
        ("./page.md", "page/", True),
        ("././page.md", "page/", True),
        ("guide/./page.md", "guide/page/", True),
        ("guide//page.md", "guide/page/", True),
        ("guide/../page.md", "guide/../page.md", False),
        ("./missing.md", "./missing.md", False),
        ("./page.md?lang=en", "./page.md?lang=en", False),
        ("./page.md#section", "./page.md#section", False),
        (
            "./page.md?file=examples/../page.md#examples/../section.md",
            "./page.md?file=examples/../page.md#examples/../section.md",
            False,
        ),
        (
            "viewer.html?file=examples/../page.md",
            "viewer.html?file=examples/../page.md",
            False,
        ),
        ("?file=examples/../page.md", "?file=examples/../page.md", False),
        ("#examples/../page.md", "#examples/../page.md", False),
        (
            "https://example.com/./page.md",
            "https://example.com/./page.md",
            False,
        ),
        ("//example.com/./page.md", "//example.com/./page.md", False),
        ("/./page.md", "/./page.md", False),
    ],
)
def test_navigation_path_lookup_matches_mkdocs(
    tmp_path: Path, toml: bool, reference: str, expected: str, resolved: bool
) -> None:
    # Named and shorthand entries are supplied for the same page or URL.
    quoted = json.dumps(reference)
    if toml:
        config = _make_toml_project(
            tmp_path,
            toml_extra=(
                'nav = [{ Home = "index.md" }, '
                f"{{ Configured = {quoted} }}, {quoted}]\n"
                '[project.theme]\ncustom_dir = "overrides"\nfont = false\n'
            ),
        )
    else:
        config = _make_yml_project(
            tmp_path,
            yml_extra=(
                "  custom_dir: overrides\n  font: false\n"
                f"nav:\n  - Home: index.md\n  - Configured: {quoted}\n"
                f"  - {quoted}"
            ),
        )
    (tmp_path / "docs" / "page.md").write_text("# Heading\n")
    guide = tmp_path / "docs" / "guide"
    guide.mkdir()
    (guide / "page.md").write_text("# Heading\n")
    custom = _make_custom_dir(tmp_path)
    (custom / "main.html").write_text(
        "{{ page.title }}\n"
        "{% for item in [nav.items[1], nav.items[2]] %}"
        "{{ item.url | safe }}|"
        '{{ "page" if item.meta is not none else "link" }}\n'
        "{% endfor %}"
    )

    _build(config)

    # Output URLs are used for resolved pages; other links are unchanged.
    kind = "page" if resolved else "link"
    navigation = [f"{expected}|{kind}"] * 2
    homepage = (tmp_path / "site" / "index.html").read_text().splitlines()
    assert homepage == ["Home", *navigation]

    # The first configured title is shared by both references and the page.
    if resolved:
        output = tmp_path / "site" / expected / "index.html"
        assert output.read_text().splitlines() == ["Configured", *navigation]


@pytest.mark.parametrize(
    ("navigation", "expected"),
    [
        ("  - index.md\n  - Later: index.md", "Hello"),
        ("  - First: index.md\n  - Second: index.md", "First"),
    ],
)
def test_first_navigation_occurrence_owns_page_title(
    tmp_path: Path, navigation: str, expected: str
) -> None:
    """Duplicate pages retain the title assigned by their first occurrence."""
    config = _make_yml_project(
        tmp_path,
        yml_extra=(f"  custom_dir: overrides\nnav:\n{navigation}"),
    )
    custom = _make_custom_dir(tmp_path)
    (custom / "main.html").write_text("{{ page.title }}", encoding="utf-8")

    _build(config)

    assert (tmp_path / "site" / "index.html").read_text() == expected


@pytest.mark.parametrize("source", ["index.md", "README.md"])
@pytest.mark.parametrize("directory_urls", [True, False])
def test_homepage_title_and_template_flag(
    tmp_path: Path, source: str, directory_urls: bool
) -> None:
    # Both root index names can also occur inside a section.
    config = _make_yml_project(
        tmp_path,
        yml_extra=(
            f"  custom_dir: overrides\nuse_directory_urls: {directory_urls}"
        ),
    )
    docs = tmp_path / "docs"
    (docs / "index.md").rename(docs / source)
    (docs / "guide").mkdir()
    (docs / "guide" / source).write_text("# Guide\n", encoding="utf-8")
    custom = _make_custom_dir(tmp_path)
    (custom / "main.html").write_text(
        '{% extends "base.html" %}\n'
        "{% block htmltitle %}{{ super() }}"
        '<meta name="homepage" content="{{ page.is_homepage }}">'
        "{% endblock %}",
        encoding="utf-8",
    )

    _build(config)

    # Only the root page suppresses its heading in the browser title.
    home = (tmp_path / "site/index.html").read_text()
    assert "<title>Test</title>" in home
    assert '<meta name="homepage" content="True">' in home
    guide = (tmp_path / "site/guide/index.html").read_text()
    assert "<title>Guide - Test</title>" in guide
    assert '<meta name="homepage" content="False">' in guide


def test_homepage_front_matter_title_takes_precedence(tmp_path: Path) -> None:
    # An explicit title overrides the homepage's heading.
    config = _make_toml_project(tmp_path)
    (tmp_path / "docs/index.md").write_text(
        "---\ntitle: Welcome\n---\n# Hello\n", encoding="utf-8"
    )

    _build(config)

    assert (
        "<title>Welcome - Test</title>"
        in (tmp_path / "site/index.html").read_text()
    )


def test_root_index_inside_navigation_section_keeps_page_title(
    tmp_path: Path,
) -> None:
    # MkDocs only treats the root index as the homepage at the top level.
    config = _make_yml_project(
        tmp_path, yml_extra="nav:\n  - Section:\n      - Home: index.md"
    )

    _build(config)

    assert (
        "<title>Home - Test</title>"
        in (tmp_path / "site/index.html").read_text()
    )


def test_only_root_index_page_becomes_navigation_homepage(
    tmp_path: Path,
) -> None:
    """Nested index paths and similarly named links are never the homepage."""
    config = _make_yml_project(
        tmp_path,
        yml_extra=(
            "  custom_dir: overrides\n"
            "nav:\n"
            "  - Guide: guide/index.md\n"
            "  - Website: https://example.com/index.md"
        ),
    )
    guide = tmp_path / "docs" / "guide"
    guide.mkdir()
    (guide / "index.md").write_text("# Guide\n", encoding="utf-8")
    custom = _make_custom_dir(tmp_path)
    (custom / "main.html").write_text(
        "{{ nav.homepage.title if nav.homepage else 'none' }}",
        encoding="utf-8",
    )

    _build(config)

    assert (tmp_path / "site" / "index.html").read_text() == "Hello"


# ---------------------------------------------------------------------------
# Theme loading: both zensical.toml and mkdocs.yml
# ---------------------------------------------------------------------------


class TestThemeLoadingToml:
    """Theme resolution via zensical.toml (Rust TOML path)."""

    def test_default_theme_build_succeeds(self, tmp_path: Path) -> None:
        """No theme.name and no custom_dir -> builtin theme used, build OK."""
        config_path = _make_toml_project(tmp_path)
        _build(config_path)  # must not raise

    def test_blog_icons_can_be_overridden(self, tmp_path: Path) -> None:
        """Blog icon settings pass through configuration to templates."""
        custom = _make_custom_dir(tmp_path)
        custom.joinpath("main.html").write_text(
            "{{ config.theme.icon.blog.back }}",
            encoding="utf-8",
        )
        config_path = _make_toml_project(
            tmp_path,
            toml_extra=(
                '[project.theme]\ncustom_dir = "overrides"\n'
                '[project.theme.icon.blog]\nback = "octicons/arrow-left-16"\n'
            ),
        )

        _build(config_path)

        assert (
            tmp_path / "site" / "index.html"
        ).read_text() == "octicons/arrow-left-16"

    def test_unknown_theme_name_raises(self, tmp_path: Path) -> None:
        """theme.name set to an uninstalled theme -> config error raised."""
        config_path = _make_toml_project(
            tmp_path,
            toml_extra='[project.theme]\nname = "definitely-not-installed"',
        )
        with pytest.raises(ConfigurationError):
            _build(config_path)

    def test_custom_dir_no_mkdocs_theme_yml_build_succeeds(
        self, tmp_path: Path
    ) -> None:
        """custom_dir, no mkdocs_theme.yml -> fallback to builtin, build OK."""
        _make_custom_dir(tmp_path)
        config_path = _make_toml_project(
            tmp_path,
            toml_extra='[project.theme]\ncustom_dir = "overrides"\n',
        )
        _build(config_path)  # must not raise

    def test_custom_dir_mkdocs_theme_yml_no_extends_build_succeeds(
        self, tmp_path: Path
    ) -> None:
        """custom_dir, mkdocs_theme.yml, no extends -> fallback to builtin."""
        _make_custom_dir(tmp_path, mkdocs_theme_yml="name: my-overrides\n")
        config_path = _make_toml_project(
            tmp_path,
            toml_extra='[project.theme]\ncustom_dir = "overrides"\n',
        )
        _build(config_path)  # must not raise

    def test_custom_dir_extends_material_build_succeeds(
        self, tmp_path: Path
    ) -> None:
        """custom_dir, extends: material -> follows chain through builtin."""
        _make_custom_dir(tmp_path, mkdocs_theme_yml="extends: material\n")
        config_path = _make_toml_project(
            tmp_path,
            toml_extra='[project.theme]\ncustom_dir = "overrides"\n',
        )
        _build(config_path)  # must not raise

    def test_custom_dir_extends_zensical_build_succeeds(
        self, tmp_path: Path
    ) -> None:
        """custom_dir, extends: zensical -> same builtin chain as material."""
        _make_custom_dir(tmp_path, mkdocs_theme_yml="extends: zensical\n")
        config_path = _make_toml_project(
            tmp_path,
            toml_extra='[project.theme]\ncustom_dir = "overrides"\n',
        )
        _build(config_path)  # must not raise

    def test_custom_dir_extends_unknown_theme_raises(
        self, tmp_path: Path
    ) -> None:
        """custom_dir extends unknown theme -> ConfigurationError raised."""
        _make_custom_dir(
            tmp_path,
            mkdocs_theme_yml="extends: definitely-not-installed-xyzzy\n",
        )
        config_path = _make_toml_project(
            tmp_path,
            toml_extra='[project.theme]\ncustom_dir = "overrides"\n',
        )
        with pytest.raises(ConfigurationError):
            _build(config_path)

    def test_name_set_custom_dir_no_extends_name_used_as_base(
        self, tmp_path: Path
    ) -> None:
        """theme.name + custom_dir, no extends -> name used as base, succeeds.

        Contrast with test_custom_dir_extends_*: when the custom_dir has an
        explicit extends the name is ignored; when it doesn't, the name
        determines the base.
        """
        _make_custom_dir(tmp_path)
        config_path = _make_toml_project(
            tmp_path,
            toml_extra=(
                '[project.theme]\nname = "material"\ncustom_dir = "overrides"\n'
            ),
        )
        _build(config_path)  # must not raise

    def test_name_set_custom_dir_extends_overrides_name(
        self, tmp_path: Path
    ) -> None:
        """theme.name + custom_dir with extends -> chain followed, name ignored.

        The build must succeed regardless of what name is, because the chain
        is driven entirely by the extends declaration in mkdocs_theme.yml.
        """
        _make_custom_dir(tmp_path, mkdocs_theme_yml="extends: zensical\n")
        config_path = _make_toml_project(
            tmp_path,
            toml_extra=(
                "[project.theme]\n"
                # name would point to the same builtin anyway, but the key
                # assertion is that the extends chain is what is followed.
                'name = "material"\n'
                'custom_dir = "overrides"\n'
            ),
        )
        _build(config_path)  # must not raise

    def test_custom_dir_extends_installed_theme_chain_applies_palette(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """custom_dir -> installed theme -> preserve inherited palette.

        Chain under test:

        - overrides/mkdocs_theme.yml: extends: demo-installed-theme
        - demo-installed-theme/mkdocs_theme.yml:
            - extends: zensical
            - palette:
                - scheme: slate

        The final rendered config must include the inherited `slate` scheme.
        """
        installed_theme_name = "demo-installed-theme"

        # custom_dir extends an installed theme by name
        _make_custom_dir(
            tmp_path,
            mkdocs_theme_yml=f"extends: {installed_theme_name}\n",
        )

        # fake installed theme extends zensical and sets a slate palette
        installed_theme_dir = tmp_path / "demo_theme"
        installed_theme_dir.mkdir()
        (installed_theme_dir / "mkdocs_theme.yml").write_text(
            "extends: zensical\npalette:\n- scheme: slate\n",
            encoding="utf-8",
        )

        original_get_theme_dir = cfg_module.get_theme_dir

        def fake_get_theme_dir(name: str) -> str:
            if name == installed_theme_name:
                return str(installed_theme_dir)
            return original_get_theme_dir(name)

        monkeypatch.setattr(cfg_module, "get_theme_dir", fake_get_theme_dir)

        config_path = _make_toml_project(
            tmp_path,
            toml_extra='[project.theme]\ncustom_dir = "overrides"\n',
        )
        _build(config_path)

        html = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
        assert 'data-md-color-scheme="slate"' in html


class TestThemeLoadingYml:
    """Theme resolution via mkdocs.yml (Python/YAML path)."""

    def test_default_theme_build_succeeds(self, tmp_path: Path) -> None:
        """theme.name = material (explicit) -> builtin theme, build OK."""
        config_path = _make_yml_project(tmp_path)
        _build(config_path)  # must not raise

    def test_unknown_theme_name_raises(self, tmp_path: Path) -> None:
        """theme.name set to an uninstalled theme -> config error raised."""
        config_path = _make_yml_project(
            tmp_path,
            yml_extra="theme:\n  name: definitely-not-installed-xyzzy",
        )
        with pytest.raises(ConfigurationError):
            _build(config_path)

    def test_custom_dir_no_mkdocs_theme_yml_build_succeeds(
        self, tmp_path: Path
    ) -> None:
        """custom_dir, no mkdocs_theme.yml -> fallback to builtin, build OK."""
        _make_custom_dir(tmp_path)
        config_path = _make_yml_project(
            tmp_path,
            yml_extra="theme:\n  name: material\n  custom_dir: overrides",
        )
        _build(config_path)  # must not raise

    def test_custom_dir_extends_material_build_succeeds(
        self, tmp_path: Path
    ) -> None:
        """custom_dir, extends: material -> follows builtin chain, succeeds."""
        _make_custom_dir(tmp_path, mkdocs_theme_yml="extends: material\n")
        config_path = _make_yml_project(
            tmp_path,
            yml_extra="theme:\n  name: material\n  custom_dir: overrides",
        )
        _build(config_path)  # must not raise

    def test_custom_dir_extends_installed_theme_chain_applies_palette(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """custom_dir -> installed theme -> preserve inherited palette."""
        installed_theme_name = "demo-installed-theme"

        # custom_dir extends an installed theme by name
        _make_custom_dir(
            tmp_path,
            mkdocs_theme_yml=f"extends: {installed_theme_name}\n",
        )

        # fake installed theme extends zensical and sets a slate palette
        installed_theme_dir = tmp_path / "demo_theme"
        installed_theme_dir.mkdir()
        (installed_theme_dir / "mkdocs_theme.yml").write_text(
            "extends: zensical\npalette:\n- scheme: slate\n",
            encoding="utf-8",
        )

        original_get_theme_dir = cfg_module.get_theme_dir

        def fake_get_theme_dir(name: str) -> str:
            if name == installed_theme_name:
                return str(installed_theme_dir)
            return original_get_theme_dir(name)

        monkeypatch.setattr(cfg_module, "get_theme_dir", fake_get_theme_dir)

        config_path = _make_yml_project(
            tmp_path,
            yml_extra="theme:\n  name: material\n  custom_dir: overrides",
        )
        _build(config_path)

        html = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
        assert 'data-md-color-scheme="slate"' in html

    def test_custom_dir_extends_unknown_theme_raises(
        self, tmp_path: Path
    ) -> None:
        """custom_dir extends unknown theme -> ConfigurationError raised."""
        _make_custom_dir(
            tmp_path,
            mkdocs_theme_yml="extends: definitely-not-installed-xyzzy\n",
        )
        config_path = _make_yml_project(
            tmp_path,
            yml_extra="theme:\n  name: material\n  custom_dir: overrides",
        )
        with pytest.raises(ConfigurationError):
            _build(config_path)


@pytest.mark.parametrize(
    ("site_url", "repo_url", "edit_uri", "canonical", "edit"),
    [
        (
            "https://example.org/base",
            "https://github.com/team/repo",
            "/",
            "https://example.org/base/guide/",
            "https://github.com/guide.md",
        ),
        (
            "https://example.org/base?x=1#part",
            "https://github.com/team/repo/",
            "edit/main/docs/../docs",
            "https://example.org/base/guide/",
            "https://github.com/team/repo/edit/main/docs/guide.md",
        ),
        (
            "https://example.org/base",
            "https://github.com/team/repo",
            "/edit/main",
            "https://example.org/base/guide/",
            "https://github.com/edit/main/guide.md",
        ),
        (
            "https://example.org/base",
            "https://github.com/team/repo",
            "//edit.example.org/main",
            "https://example.org/base/guide/",
            "https://edit.example.org/main/guide.md",
        ),
        (
            "https://example.org/base",
            "https://github.com/team/repo",
            "?branch=main",
            "https://example.org/base/guide/",
            "https://github.com/team/repo?branch=main/guide.md",
        ),
        (
            "https://example.org/base",
            "https://github.com/team/repo",
            "#main",
            "https://example.org/base/guide/",
            "https://github.com/team/repo#main/guide.md",
        ),
        (
            "",
            "https://github.com/team/repo",
            "",
            "/guide/",
            None,
        ),
        (
            "",
            "https://github.com/team/repo",
            "http://edit.example.org",
            "/guide/",
            "https://github.com/team/repo/http://edit.example.org/guide.md",
        ),
        (
            "",
            None,
            "https://edit.example.org",
            "/guide/",
            None,
        ),
        (
            "https://example.org/base?x=1#part",
            "https://github.com/team/repo",
            "https://edit.example.org/main/../docs",
            "https://example.org/base/guide/",
            "https://edit.example.org/docs/guide.md",
        ),
        (
            "",
            "https://github.com/team/repo",
            "HTTP://edit.example.org",
            "/guide/",
            "https://github.com/team/repo/HTTP://edit.example.org/guide.md",
        ),
        (
            "",
            None,
            "HTTPS://edit.example.org",
            "/guide/",
            None,
        ),
        (
            "https://example.org/some path",
            "https://github.com/team/repo",
            "/some path",
            "https://example.org/some path/guide/",
            "https://github.com/some path/guide.md",
        ),
    ],
)
def test_page_urls_in_generated_html(
    tmp_path: Path,
    site_url: str,
    repo_url: str | None,
    edit_uri: str,
    canonical: str,
    edit: str | None,
) -> None:
    # URL forms and retained compatibility boundaries are checked in HTML.
    extra = f'site_url = "{site_url}"\nedit_uri = "{edit_uri}"\n'
    if repo_url is not None:
        extra += f'repo_url = "{repo_url}"\n'
    extra += (
        '[project.theme]\nfeatures = ["content.action.edit"]\nfont = false\n'
    )
    config_path = _make_toml_project(tmp_path, toml_extra=extra)
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")

    _build(config_path)

    output = tmp_path / "site" / "guide" / "index.html"
    html = output.read_text(encoding="utf-8")
    assert f'<link rel="canonical" href="{canonical}">' in html
    if site_url == "https://example.org/base?x=1#part":
        # MkDocs' appended slash is retained in the homepage fragment.
        homepage = (tmp_path / "site" / "index.html").read_text()
        expected_home = "https://example.org/base/?x=1#part/"
        assert f'<link rel="canonical" href="{expected_home}">' in homepage
    if edit is None:
        assert 'title="Edit this page"' not in html
    else:
        assert f'href="{edit}"' in html


@pytest.mark.parametrize(
    ("host", "edit_prefix"),
    [
        ("github.com", "edit/master"),
        ("gitlab.com", "edit/master"),
        ("bitbucket.org", "src/default"),
    ],
)
def test_default_edit_links_with_nested_docs_directory(
    tmp_path: Path, host: str, edit_prefix: str
) -> None:
    # A repository edit link is inferred for a nested source directory.
    config_path = _make_toml_project(
        tmp_path,
        toml_extra=(
            'docs_dir = "docs/zensical"\n'
            f'repo_url = "https://{host}/team/repo"\n'
            "[project.theme]\n"
            'features = ["content.action.edit"]\nfont = false\n'
        ),
    )
    docs = tmp_path / "docs" / "zensical"
    docs.mkdir()
    (docs / "guide.md").write_text("# Guide\n", encoding="utf-8")

    _build(config_path)

    # The page must be built with a URL path in its repository edit link.
    output = tmp_path / "site" / "guide" / "index.html"
    html = output.read_text(encoding="utf-8")
    edit_url = f"https://{host}/team/repo/{edit_prefix}/docs/zensical/guide.md"
    assert f'href="{edit_url}"' in html


@pytest.mark.parametrize(
    "source", ["[draft] page.md", "[draft]/[EN] café 100%.md"]
)
@pytest.mark.parametrize(
    ("repo_url", "edit_uri", "edit_base"),
    [
        (
            "https://github.com/team/repo",
            None,
            "https://github.com/team/repo/edit/master/docs/",
        ),
        (
            "https://gitlab.com/team/repo",
            None,
            "https://gitlab.com/team/repo/edit/master/docs/",
        ),
        (
            "https://github.com/team/repo",
            "edit/main/docs",
            "https://github.com/team/repo/edit/main/docs/",
        ),
        (
            "https://github.com/team/repo",
            "https://edit.example.org/docs",
            "https://edit.example.org/docs/",
        ),
        (
            "https://github.com/team/repo",
            "//[::1]:8000/docs",
            "https://[::1]:8000/docs/",
        ),
        ("https://github.com/team/repo", "", None),
    ],
)
def test_edit_links_with_brackets_in_source_paths(
    tmp_path: Path,
    source: str,
    repo_url: str,
    edit_uri: str | None,
    edit_base: str | None,
) -> None:
    # Both default and explicit edit URLs are used with bracketed source paths.
    extra = f'repo_url = "{repo_url}"\n'
    if edit_uri is not None:
        extra += f'edit_uri = "{edit_uri}"\n'
    extra += (
        '[project.theme]\nfeatures = ["content.action.edit"]\nfont = false\n'
    )
    config_path = _make_toml_project(tmp_path, toml_extra=extra)
    document = tmp_path / "docs" / source
    document.parent.mkdir(parents=True, exist_ok=True)
    document.write_text("# Draft\n", encoding="utf-8")

    _build(config_path)

    # The page must be built, with the original path retained in its edit link.
    output = tmp_path / "site" / source.removesuffix(".md") / "index.html"
    html = output.read_text(encoding="utf-8")
    if edit_base is None:
        assert 'title="Edit this page"' not in html
    else:
        assert f'href="{edit_base}{source}"' in html


@pytest.mark.parametrize(
    "setting",
    ["site_descripton: typo", "plugins: [search, search]"],
)
def test_cli_strict_rejects_configuration_warnings_before_cleaning(
    tmp_path: Path,
    setting: str,
) -> None:
    config_file = _make_yml_project(tmp_path, yml_extra=setting)
    output = tmp_path / "site"
    output.mkdir()
    sentinel = output / "keep.txt"
    sentinel.write_text("existing output")

    with (
        pytest.warns(UserWarning, match="Unrecognised|multiple times"),
        pytest.raises(
            RuntimeError,
            match="Configuration warnings in strict mode",
        ),
    ):
        zensical.build(str(config_file), {"clean": False, "strict": True})

    assert sentinel.read_text() == "existing output"


def test_null_navigation_infers_pages(tmp_path: Path) -> None:
    config_file = _make_yml_project(tmp_path, yml_extra="nav: null")
    (tmp_path / "docs" / "other.md").write_text("# Other")

    _build(config_file)

    html = (tmp_path / "site" / "index.html").read_text()
    assert re.search(r'href="(?:\./)?other/"', html)


@pytest.mark.parametrize("standalone", [False, True])
def test_theme_static_templates_are_rendered(
    tmp_path: Path,
    standalone: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    custom = _make_custom_dir(tmp_path)
    parent = tmp_path / "parent"
    parent.mkdir()
    parent_config = "static_templates: [parent.html, theme.html]\n"
    if not standalone:
        parent_config += "extends: material\n"
    (parent / "mkdocs_theme.yml").write_text(parent_config)
    (parent / "parent.html").write_text("{{ config.site_name }}: parent.html")
    (custom / "mkdocs_theme.yml").write_text(
        "extends: parent\nstatic_templates: [theme.html, nested/theme.html]\n"
    )
    original_get_theme_dir = cfg_module.get_theme_dir

    def get_theme_dir(name: str) -> str:
        if name == "parent":
            return str(parent)
        return original_get_theme_dir(name)

    monkeypatch.setattr(cfg_module, "get_theme_dir", get_theme_dir)

    (custom / "nested").mkdir()
    templates = [
        "theme.html",
        "nested/theme.html",
        "user.html",
        "nested/user.html",
    ]
    for name in templates:
        (custom / name).write_text("{{ config.site_name }}: " + name)

    # A minimal page template is supplied for the standalone custom theme.
    (custom / "main.html").write_text("{{ page.content | safe }}")
    name = "null" if standalone else "material"
    config = _make_yml_project(
        tmp_path,
        yml_extra=(
            f"theme:\n  name: {name}\n  custom_dir: overrides\n"
            "  static_templates: [user.html, nested/user.html, theme.html]\n"
        ),
    )

    _build(config)

    for name in [*templates, "parent.html"]:
        assert (tmp_path / "site" / name).read_text() == "Test: " + name
