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

import subprocess
import sys
import textwrap
import threading
from typing import TYPE_CHECKING

import pytest

import zensical
from tests.integration.helpers import wait_for_serve

if TYPE_CHECKING:
    from collections.abc import Callable
    from io import TextIOWrapper
    from pathlib import Path


def _wait_for(
    condition: Callable[[], bool],
    process: subprocess.Popen[str],
    output: Callable[[], str],
    *,
    timeout: float = 30.0,
) -> None:
    """Wait for a serve-process condition or report its captured output."""
    wait_for_serve(condition, process, output, timeout=timeout)


def _collect_output(stream: TextIOWrapper, lines: list[str]) -> None:
    """Collect process output without blocking its pipes."""
    lines.extend(stream)


def test_validation_reports_issues_after_rendering(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """Validation reports source and link issues after page rendering."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "# Hello\n\n[normal](missing.md)\n\n[autoref][missing-id]\n",
        encoding="utf-8",
    )
    (docs / "other.md").write_text("# Other\n", encoding="utf-8")
    (tmp_path / "watched.md").write_text(
        "# Watched support file\n", encoding="utf-8"
    )
    config = tmp_path / "zensical.toml"
    config.write_text(
        """
[project]
site_name = "Test"
watch = ["watched.md"]

[project.validation]
unresolved_references = true
""".lstrip(),
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": True, "strict": False})

    captured = capfd.readouterr()
    assert "page does not exist" in captured.err
    assert "unresolved link reference" in captured.err
    assert "2 issues found" in captured.err
    assert captured.err.count("2 issues found") == 1

    (docs / "index.md").write_text("# Hello\n", encoding="utf-8")
    zensical.build(str(config), {"clean": True, "strict": False})

    captured = capfd.readouterr()
    assert "No issues found" in captured.err
    assert "2 issues found" not in captured.err


@pytest.mark.parametrize(
    ("config_shape", "setting", "issue_count"),
    [
        ("mkdocs", "warn", 2),
        ("mkdocs", "info", 2),
        ("mkdocs", "ignore", 0),
        ("zensical", True, 3),
        ("zensical", False, 0),
    ],
)
def test_complete_validation_shapes_control_diagnostics(
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    config_shape: str,
    setting: str | bool,
    issue_count: int,
) -> None:
    """Apply the complete validation configuration to page diagnostics."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "# Home\n\n[Missing page](missing.md)\n\n"
        "[Missing anchor](other.md#missing)\n\n[Missing reference][unknown]\n",
        encoding="utf-8",
    )
    (docs / "other.md").write_text("# Other\n", encoding="utf-8")
    if config_shape == "mkdocs":
        validation = textwrap.dedent(
            f"""
            [project.validation.nav]
            omitted_files = "{setting}"
            not_found = "{setting}"
            absolute_links = "{setting}"

            [project.validation.links]
            not_found = "{setting}"
            anchors = "{setting}"
            absolute_links = "{setting}"
            unrecognized_links = "{setting}"
            """
        )
    else:
        value = str(setting).lower()
        validation = textwrap.dedent(
            f"""
            [project.validation]
            unresolved_references = {value}
            unresolved_footnotes = {value}
            unused_definitions = {value}
            unused_footnotes = {value}
            shadowed_definitions = {value}
            shadowed_footnotes = {value}
            invalid_links = {value}
            invalid_link_anchors = {value}
            absolute_links_relative_to_docs = {value}
            """
        )
    config = tmp_path / "zensical.toml"
    config.write_text(
        '[project]\nsite_name = "Test"\n' + validation, encoding="utf-8"
    )

    zensical.build(str(config), {"clean": True, "strict": False})

    # Native source checks are kept alongside the common page and anchor checks.
    captured = capfd.readouterr()
    if issue_count:
        assert f"{issue_count} issues found" in captured.err
        assert "page does not exist" in captured.err
        assert "anchor does not exist" in captured.err
        assert ("unresolved link reference" in captured.err) is (
            config_shape == "zensical"
        )
    else:
        assert "Warning:" not in captured.err


@pytest.mark.parametrize("directory_urls", [True, False])
def test_validation_supports_markdown_urls_with_trailing_slashes(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], directory_urls: bool
) -> None:
    """Resolve trailing-slash links and report missing targets and anchors."""
    # A nested target is linked from a non-index page, with an optional anchor.
    docs = tmp_path / "docs"
    target_dir = docs / "foo" / "bar"
    target_dir.mkdir(parents=True)
    source = docs / "page.md"
    source.write_text(
        "# Source\n\n[hello](foo/bar/hello.md/)\n\n"
        "[hello](foo/bar/hello.md/#anchor)\n\n"
        "[reference][target]\n\n[target]: foo/bar/hello.md/#anchor\n",
        encoding="utf-8",
    )
    (target_dir / "hello.md").write_text("# Anchor\n", encoding="utf-8")
    config = tmp_path / "zensical.toml"
    config.write_text(
        '[project]\nsite_name = "Test"\n'
        f"use_directory_urls = {str(directory_urls).lower()}\n",
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": True, "strict": False})

    captured = capfd.readouterr()
    assert "No issues found" in captured.err
    output_path = "page/index.html" if directory_urls else "page.html"
    html = (tmp_path / "site" / output_path).read_text(encoding="utf-8")
    target = "../foo/bar/hello/" if directory_urls else "foo/bar/hello.html"
    assert f'href="{target}"' in html
    assert f'href="{target}#anchor"' in html

    # Missing targets and Markdown files used as directories are reported.
    source.write_text(
        "# Source\n\n[missing](foo/bar/missing.md/)\n\n"
        "[missing](foo/bar/missing.md/#anchor)\n\n"
        "[anchor](foo/bar/hello.md/#missing)\n\n"
        "[child](foo/bar/hello.md/child)\n",
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": True, "strict": False})

    captured = capfd.readouterr()
    assert "4 issues found" in captured.err
    assert "page does not exist" in captured.err
    assert "anchor does not exist" in captured.err


@pytest.mark.parametrize("config_format", ["yaml", "toml"])
@pytest.mark.parametrize("directory_urls", [True, False])
@pytest.mark.parametrize("config_shape", ["mkdocs", "zensical"])
def test_validation_supports_absolute_links_relative_to_docs(
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    config_format: str,
    directory_urls: bool,
    config_shape: str,
) -> None:
    """Validate rooted targets and anchors with a custom docs directory."""
    docs = tmp_path / "source"
    guide = docs / "guide"
    guide.mkdir(parents=True)
    source = guide / "page.md"
    source.write_text(
        "# Source\n\n[Home](/index.md)\n\n"
        "[Reference][target]\n\n[target]: /index.md#anchor\n\n"
        "[Query](/index.md?view=full#anchor)\n\n"
        "[External](//example.org/missing.md#anchor)\n",
        encoding="utf-8",
    )
    (docs / "index.md").write_text("# Anchor\n", encoding="utf-8")
    if config_format == "yaml":
        validation = (
            "validation:\n  links:\n    absolute_links: relative_to_docs\n"
            if config_shape == "mkdocs"
            else "validation:\n  absolute_links_relative_to_docs: true\n"
        )
        config = tmp_path / "mkdocs.yml"
        config.write_text(
            "site_name: Test\ndocs_dir: source\n"
            f"use_directory_urls: {str(directory_urls).lower()}\n{validation}",
            encoding="utf-8",
        )
    else:
        validation = (
            '[project.validation.links]\nabsolute_links = "relative_to_docs"\n'
            if config_shape == "mkdocs"
            else (
                "[project.validation]\nabsolute_links_relative_to_docs = true\n"
            )
        )
        config = tmp_path / "zensical.toml"
        config.write_text(
            '[project]\nsite_name = "Test"\ndocs_dir = "source"\n'
            f"use_directory_urls = {str(directory_urls).lower()}\n"
            + validation,
            encoding="utf-8",
        )

    zensical.build(str(config), {"clean": True, "strict": True})

    assert "No issues found" in capfd.readouterr().err

    # Rooted missing pages and anchors are still reported after conversion.
    source.write_text(
        "# Source\n\n[Missing](/missing.md)\n\n"
        "[Missing anchor](/index.md#missing)\n\n"
        "[Missing query target](/missing.md?view=full#anchor)\n",
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": True, "strict": False})

    captured = capfd.readouterr()
    assert "3 issues found" in captured.err
    assert "page does not exist" in captured.err
    assert "anchor does not exist" in captured.err


def test_validation_reports_missing_images(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """Images must reference a file that exists in the documentation."""
    docs = tmp_path / "docs"
    assets = docs / "assets"
    assets.mkdir(parents=True)
    (assets / "present.png").write_bytes(b"image")
    (docs / "index.md").write_text(
        "# Hello\n\n"
        "![present](assets/present.png)\n\n"
        "![missing](assets/missing.png)\n\n"
        "![external](https://example.com/missing.png)\n\n"
        "![network](//example.com/missing.png)\n\n"
        "![defined][asset]\n\n"
        "[asset]: assets/missing.png\n",
        encoding="utf-8",
    )
    config = tmp_path / "zensical.toml"
    config.write_text('[project]\nsite_name = "Test"\n', encoding="utf-8")

    zensical.build(str(config), {"clean": True, "strict": False})

    captured = capfd.readouterr()
    assert "2 issues found" in captured.err
    assert "image does not exist" in captured.err
    assert "page does not exist" not in captured.err

    # Strict builds fail when an image cannot be resolved.
    with pytest.raises(RuntimeError, match="--strict"):
        zensical.build(str(config), {"clean": True, "strict": True})

    # Disabling link validation also disables image validation.
    config.write_text(
        '[project]\nsite_name = "Test"\n\n'
        "[project.validation]\ninvalid_links = false\n",
        encoding="utf-8",
    )
    zensical.build(str(config), {"clean": True, "strict": False})

    assert "No issues found" in capfd.readouterr().err


@pytest.mark.parametrize(
    ("href", "image_issues", "page_issues", "anchor_issues"),
    [
        ("missing.png", 1, 0, 0),
        ("present.png", 0, 0, 0),
        ("missing.md", 1, 1, 0),
        ("present.md#missing", 0, 0, 1),
    ],
)
def test_validation_checks_shared_image_and_link_definitions(
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    href: str,
    image_issues: int,
    page_issues: int,
    anchor_issues: int,
) -> None:
    """Validate both uses of a shared image and link definition."""
    # One definition is shared by an image and a download link.
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "present.png").write_bytes(b"image")
    (docs / "present.md").write_text("# Present\n", encoding="utf-8")
    (docs / "index.md").write_text(
        "# Hello\n\n"
        "![Diagram][asset]\n\n"
        "[Download][asset]\n\n"
        f"[asset]: {href}\n",
        encoding="utf-8",
    )
    config = tmp_path / "zensical.toml"
    config.write_text('[project]\nsite_name = "Test"\n', encoding="utf-8")

    zensical.build(str(config), {"clean": True, "strict": False})

    # Image checks and page-link checks are retained independently.
    captured = capfd.readouterr()
    expected_issues = image_issues + page_issues + anchor_issues
    assert captured.err.count("Warning:") == expected_issues
    assert ("image does not exist" in captured.err) == bool(image_issues)
    assert ("page does not exist" in captured.err) == bool(page_issues)
    assert ("anchor does not exist" in captured.err) == bool(anchor_issues)

    if expected_issues:
        # A missing destination or anchor is rejected by a strict build.
        with pytest.raises(RuntimeError, match="--strict"):
            zensical.build(str(config), {"clean": True, "strict": True})
    else:
        # An existing shared image destination is accepted in strict mode.
        zensical.build(str(config), {"clean": True, "strict": True})


def test_validation_reports_unresolved_autorefs(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """Autorefs that fail to resolve are reported as invalid links."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "# Hello\n\n[normal](missing.md)\n\n[autoref][missing-id]\n",
        encoding="utf-8",
    )
    (docs / "other.md").write_text("# Other\n", encoding="utf-8")
    config = tmp_path / "zensical.toml"
    config.write_text(
        """
[project]
site_name = "Test"

[project.plugins.autorefs]
""".lstrip(),
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": True, "strict": False})

    captured = capfd.readouterr()
    assert "page does not exist" in captured.err
    assert "unresolved autoref" in captured.err
    assert "2 issues found" in captured.err
    assert captured.err.count("2 issues found") == 1

    (docs / "index.md").write_text("# Hello\n", encoding="utf-8")
    zensical.build(str(config), {"clean": True, "strict": False})

    captured = capfd.readouterr()
    assert "No issues found" in captured.err
    assert "2 issues found" not in captured.err


def test_validation_reports_references_resolved_by_autorefs(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """The deprecated unresolved_references setting keeps its original
    behavior, reporting references even when autorefs resolve them."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "# Home\n\n[Target][target-heading]\n", encoding="utf-8"
    )
    (docs / "other.md").write_text(
        "# Other\n\n## target-heading\n", encoding="utf-8"
    )
    config = tmp_path / "zensical.toml"
    config.write_text(
        """
[project]
site_name = "Test"

[project.plugins.autorefs]

[project.validation]
unresolved_references = true
""".lstrip(),
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": True, "strict": False})

    captured = capfd.readouterr()
    assert "unresolved link reference" in captured.err
    assert "unresolved autoref" not in captured.err
    assert "1 issue found" in captured.err
    output = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert 'href="other/#target-heading"' in output


def test_validation_refreshes_cached_autoref_resolutions(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """Validation refreshes autorefs when targets are added and removed."""
    docs = tmp_path / "docs"
    docs.mkdir()
    identifier = "validation-target-only-available-after-rebuild"
    (docs / "index.md").write_text(
        f"# Home\n\n[Target][{identifier}]\n", encoding="utf-8"
    )
    target = docs / "other.md"
    target.write_text("# Other\n", encoding="utf-8")
    stable_identifier = "validation-stable-target"
    stable_marker = "validation-stable-cache-sentinel"
    (docs / "stable.md").write_text(
        (
            f"# Stable\n\n[{stable_marker}][{stable_identifier}]\n\n"
            f"## {stable_identifier}\n"
        ),
        encoding="utf-8",
    )
    config = tmp_path / "zensical.toml"
    config.write_text(
        """
[project]
site_name = "Test"

[project.plugins.autorefs]
""".lstrip(),
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": True, "strict": False})

    captured = capfd.readouterr()
    assert "unresolved autoref" in captured.err
    marker = stable_marker.encode()

    def stable_cache_entries() -> dict[str, bytes]:
        cache_dir = tmp_path / ".cache"
        return {
            path.name: data
            for path in cache_dir.iterdir()
            if path.is_file() and marker in (data := path.read_bytes())
        }

    stable_cache = stable_cache_entries()
    assert stable_cache

    target.write_text(f"# Other\n\n## {identifier}\n", encoding="utf-8")
    zensical.build(str(config), {"clean": False, "strict": False})

    captured = capfd.readouterr()
    assert "No issues found" in captured.err
    assert "unresolved autoref" not in captured.err
    output = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert f'href="other/#{identifier}"' in output
    assert stable_cache_entries() == stable_cache

    target.write_text("# Other\n", encoding="utf-8")
    zensical.build(str(config), {"clean": False, "strict": False})

    captured = capfd.readouterr()
    assert "unresolved autoref" in captured.err
    output = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert f'href="other/#{identifier}"' not in output
    assert stable_cache_entries() == stable_cache


def test_serve_refreshes_autorefs_before_validation(tmp_path: Path) -> None:
    """Serving resolves a fixed autoref without reporting a stale snapshot."""
    docs = tmp_path / "docs"
    docs.mkdir()
    identifier = "serve-target-only-available-after-rebuild"
    (docs / "index.md").write_text(
        f"# Home\n\n[Target][{identifier}]\n", encoding="utf-8"
    )
    target = docs / "other.md"
    target.write_text("# Other\n", encoding="utf-8")
    config = tmp_path / "zensical.toml"
    config.write_text(
        """
[project]
site_name = "Test"
dev_addr = "127.0.0.1:0"

[project.plugins.autorefs]
""".lstrip(),
        encoding="utf-8",
    )

    process = subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            "-m",
            "zensical",
            "serve",
            "--config-file",
            str(config),
        ],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    assert process.stdout is not None
    assert process.stderr is not None
    stdout: list[str] = []
    stderr: list[str] = []
    threads = [
        threading.Thread(
            target=_collect_output,
            args=(process.stdout, stdout),
            daemon=True,
        ),
        threading.Thread(
            target=_collect_output,
            args=(process.stderr, stderr),
            daemon=True,
        ),
    ]
    for thread in threads:
        thread.start()

    def output() -> str:
        return "".join(stdout + stderr)

    try:
        _wait_for(lambda: "1 issue found" in "".join(stderr), process, output)
        offset = len(stderr)

        target.write_text(f"# Other\n\n## {identifier}\n", encoding="utf-8")
        _wait_for(
            lambda: "No issues found" in "".join(stderr[offset:]),
            process,
            output,
        )

        rebuild_output = "".join(stderr[offset:])
        assert "unresolved autoref" not in rebuild_output
        rendered = tmp_path / "site" / "index.html"
        _wait_for(
            lambda: (
                rendered.exists()
                and f'href="other/#{identifier}"'
                in rendered.read_text(encoding="utf-8")
            ),
            process,
            output,
        )
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        for thread in threads:
            thread.join(timeout=1)


def test_cached_template_autorefs_refresh_with_targets(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """Autorefs introduced by cached templates use current target data."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("# Home\n", encoding="utf-8")
    target = docs / "other.md"
    target.write_text("# Other\n", encoding="utf-8")

    identifier = "template-autoref-target"
    overrides = tmp_path / "overrides"
    overrides.mkdir()
    (overrides / "main.html").write_text(
        (
            "<main>{{ page.content }}</main>"
            f'<autoref identifier="{identifier}">Target</autoref>'
        ),
        encoding="utf-8",
    )
    config = tmp_path / "zensical.toml"
    config.write_text(
        """
[project]
site_name = "Test"

[project.theme]
custom_dir = "overrides"

[project.plugins.autorefs]
""".lstrip(),
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": True, "strict": False})
    output = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert f'href="other/#{identifier}"' not in output

    # Template autorefs cannot be located in the Markdown source, so they
    # are reported as page-level issues without a source location
    captured = capfd.readouterr()
    assert f"unresolved autoref `{identifier}` in index.md" in captured.err
    assert f"unresolved autoref `{identifier}` in other.md" in captured.err
    assert "2 issues found" in captured.err

    target.write_text(f"# Other\n\n## {identifier}\n", encoding="utf-8")
    zensical.build(str(config), {"clean": False, "strict": False})
    output = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert f'href="other/#{identifier}"' in output

    captured = capfd.readouterr()
    assert "No issues found" in captured.err


def test_cached_template_refreshes_when_page_autoref_changes(
    tmp_path: Path,
) -> None:
    """Page-local autoref facts participate in the template cache key."""
    docs = tmp_path / "docs"
    docs.mkdir()
    source = docs / "index.md"
    source.write_text(
        "# Home\n\n[First title][first-target]\n", encoding="utf-8"
    )
    (docs / "other.md").write_text(
        "# Other\n\n## first-target\n\n## second-target\n",
        encoding="utf-8",
    )
    config = tmp_path / "zensical.toml"
    config.write_text(
        """
[project]
site_name = "Test"

[project.plugins.autorefs]
""".lstrip(),
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": True, "strict": False})
    output = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert 'href="other/#first-target">First title</a>' in output

    # Both references occupy page-local slot zero. Only their cached facts
    # distinguish the template inputs after the Markdown pass.
    source.write_text(
        "# Home\n\n[Second title][second-target]\n", encoding="utf-8"
    )
    zensical.build(str(config), {"clean": False, "strict": False})
    output = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert 'href="other/#second-target">Second title</a>' in output
    assert 'href="other/#first-target">First title</a>' not in output
