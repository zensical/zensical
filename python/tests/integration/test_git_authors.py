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

# ruff: noqa: S603, S607  # Fixed Git commands are run in temporary repositories.

"""Exercise native authorship against real Git history and rendered output."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import pytest
from bs4 import BeautifulSoup, Tag

import zensical

if TYPE_CHECKING:
    from pathlib import Path


def git(
    root: Path,
    *args: str,
    name: str = "Alice",
    email: str = "alice@example.org",
) -> str:
    """Run Git with a fixed author identity and timestamp."""
    env = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": "Builder",
        "GIT_COMMITTER_EMAIL": "builder@example.org",
        "GIT_AUTHOR_DATE": "2024-01-01T12:34:56+0200",
        "GIT_COMMITTER_DATE": "2024-01-01T12:34:56+0200",
    }
    return subprocess.check_output(
        [
            "git",
            "-c",
            "commit.gpgsign=false",
            "-c",
            f"core.hooksPath={os.devnull}",
            "-C",
            str(root),
            *args,
        ],
        env=env,
        text=True,
    ).strip()


def repository(root: Path) -> Path:
    """Create two pages with unequal contributions by Alice and Bob."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "--template=")
    docs = root / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "# Home\n\n{{ git_page_authors }}\n\n{{ git_site_authors }}\n",
        encoding="utf-8",
    )
    (docs / "other.md").write_text("# Other\n", encoding="utf-8")
    git(root, "add", "docs")
    git(root, "commit", "-qm", "Create documentation")

    page = docs / "index.md"
    page.write_text(
        page.read_text(encoding="utf-8") + "Bob's addition.\n", encoding="utf-8"
    )
    git(root, "add", "docs")
    git(
        root, "commit", "-qm", "Add a line", name="Bob", email="BOB@example.org"
    )
    return docs


def build(
    root: Path,
    options: str = "",
    *,
    plugins: str | None = None,
    strict: bool = False,
) -> BeautifulSoup:
    """Build the site and expose authorship template variables."""
    overrides = root / "overrides"
    overrides.mkdir(exist_ok=True)
    (overrides / "main.html").write_text(
        "{% if page is defined %}\n"
        "{{ page.content | safe }}\n"
        '<div id="page-summary">'
        "{{ git_page_authors | default('absent') | safe }}</div>\n"
        '<div id="site-summary">'
        "{{ git_site_authors | default('absent') | safe }}</div>\n"
        '<script id="info" type="application/json">'
        "{{ git_info | default(none) | tojson }}</script>\n"
        "{% endif %}\n",
        encoding="utf-8",
    )
    selected = (
        plugins if plugins is not None else "  - git-authors:\n" + options
    )
    config = root / "mkdocs.yml"
    config.write_text(
        "site_name: Native authors\ntheme:\n  custom_dir: overrides\nplugins:\n"
        + selected,
        encoding="utf-8",
    )

    zensical.build(str(config), {"clean": False, "strict": strict})

    return read(root / "site" / "index.html")


def read(path: Path) -> BeautifulSoup:
    """Read a generated HTML page."""
    return BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")


def element(html: BeautifulSoup, selector: str) -> Tag:
    """Select an expected element from generated HTML."""
    tag = html.select_one(selector)
    assert tag is not None, selector
    return tag


def info(html: BeautifulSoup) -> dict:
    """Read the authorship data exposed to templates."""
    return json.loads(element(html, "#info").get_text())


def test_page_and_site_summaries_and_template_data(tmp_path: Path) -> None:
    repository(tmp_path)

    html = build(
        tmp_path, "      show_contribution: true\n      show_line_count: true\n"
    )

    authors = info(html)
    alice, bob = authors["page_authors"]
    assert alice == {
        "name": "Alice",
        "email": "alice@example.org",
        "last_datetime": "Mon Jan  1 12:34:56 2024 +0200",
        "lines": 5,
        "lines_all_pages": 6,
        "contribution": "83.33%",
        "contribution_all_pages": "85.71%",
    }
    assert bob["name"] == "Bob"
    assert bob["email"] == "bob@example.org"
    assert bob["lines"] == bob["lines_all_pages"] == 1
    assert bob["contribution"] == "16.67%"
    assert (
        element(html, ".git-page-authors").get_text()
        == "Alice (83.33%), Bob (16.67%)"
    )
    assert (
        element(html, "#page-summary a")["href"] == "mailto:alice@example.org"
    )
    assert (
        element(html, "#site-summary").get_text()
        == "Alice: 6 lines (85.71%)Bob: 1 lines (14.29%)"
    )
    assert "{{ git_" not in html.get_text()

    # Site authors without lines on this page are represented with zero counts.
    other = info(read(tmp_path / "site" / "other" / "index.html"))
    assert len(other["page_authors"]) == 1
    assert other["site_authors"][1]["lines"] == 0
    assert other["site_authors"][1]["last_datetime"] is None
    assert (
        "(100.0%)"
        not in element(
            read(tmp_path / "site" / "other" / "index.html"), "#page-summary"
        ).get_text()
    )


def test_empty_lines_ignored_authors_sorting_and_threshold(
    tmp_path: Path,
) -> None:
    repository(tmp_path)

    html = build(
        tmp_path,
        "      count_empty_lines: false\n"
        "      authorship_threshold_percent: 25\n",
    )

    # Three of four nonempty lines belong to Alice; Bob's exact 25% is omitted.
    assert [author["name"] for author in info(html)["page_authors"]] == [
        "Alice"
    ]
    assert info(html)["page_authors"][0]["contribution"] == "75.0%"
    assert len(info(html)["site_authors"]) == 2
    assert info(html)["site_authors"][1]["lines"] == 1
    assert info(html)["site_authors"][1]["contribution"] == "25.0%"

    html = build(
        tmp_path,
        "      ignore_authors: [alice@example.org]\n"
        "      authorship_threshold_percent: 100\n"
        "      show_email_address: false\n",
    )

    assert [author["name"] for author in info(html)["page_authors"]] == ["Bob"]
    assert info(html)["page_authors"][0]["contribution"] == "100.0%"
    assert html.select_one("#page-summary a") is None


def test_co_authors_and_mailmap(tmp_path: Path) -> None:
    docs = repository(tmp_path)
    (docs / "index.md").write_text("# Shared page\n", encoding="utf-8")
    git(tmp_path, "add", "docs")
    git(
        tmp_path,
        "commit",
        "-qm",
        "Shared work\n\n"
        "Co-authored-by: Carol <carol@example.org>\n"
        "Co-authored-by: Alice <alice@example.org>",
    )
    (tmp_path / ".mailmap").write_text(
        "Canonical Alice <canonical@example.org> <alice@example.org>\n",
        encoding="utf-8",
    )

    html = build(tmp_path, "      add_co_authors: true\n")

    names = [author["name"] for author in info(html)["page_authors"]]
    assert "Canonical Alice" in names
    assert "Carol" in names
    assert len(names) == 2
    assert all(author["lines"] == 1 for author in info(html)["page_authors"])

    # Mailmap changes must be reflected even when HEAD and Markdown
    # are unchanged.
    (tmp_path / ".mailmap").write_text(
        "Renamed Alice <canonical@example.org> <alice@example.org>\n",
        encoding="utf-8",
    )
    html = build(tmp_path)

    assert info(html)["page_authors"][0]["name"] == "Renamed Alice"


@pytest.mark.parametrize("location", ["relative", "absolute", "outside"])
def test_ignore_commits_and_file_edits(tmp_path: Path, location: str) -> None:
    root = tmp_path / "project"
    docs = repository(root)
    page = docs / "index.md"
    page.write_text(
        page.read_text(encoding="utf-8").replace("# Home", "# Revised"),
        encoding="utf-8",
    )
    git(root, "add", "docs")
    git(
        root,
        "commit",
        "-qm",
        "Revise title",
        name="Carol",
        email="carol@example.org",
    )
    ignored = git(root, "rev-parse", "HEAD")
    directory = tmp_path if location == "outside" else root
    ignore_file = directory / "ignored.txt"
    ignore_file.write_text(ignored + "\n", encoding="utf-8")

    # A Windows verbatim prefix is added internally for relative paths.
    if location == "relative":
        configured = "ignored.txt"
    else:
        configured = str(ignore_file.resolve())
    options = f"      ignore_commits: '{configured}'\n"

    html = build(root, options)

    assert [author["name"] for author in info(html)["page_authors"]] == [
        "Alice",
        "Bob",
    ]

    # Edits to the ignore file must be reflected without a clean rebuild.
    ignore_file.write_text("", encoding="utf-8")

    html = build(root, options)

    assert [author["name"] for author in info(html)["page_authors"]] == [
        "Alice",
        "Bob",
        "Carol",
    ]


def test_escaping_custom_links_and_code_placeholders(tmp_path: Path) -> None:
    docs = repository(tmp_path)
    page = docs / "index.md"
    page.write_text(
        "# Escaping\n\n`{{ GIT_PAGE_AUTHORS }}`\n\n"
        "```text\n{{ git_page_authors }}\n```\n",
        encoding="utf-8",
    )
    git(tmp_path, "add", "docs")
    author_name = 'Writer & " onmouseover="alert(1)'
    git(
        tmp_path,
        "commit",
        "-qm",
        "Change author",
        name=author_name,
        email="writer@example.org",
    )

    html = build(
        tmp_path,
        '      href: "https://example.org/{name}?email={email}&literal={{name}}"\n',
    )

    writer = element(html, '#page-summary a[href*="writer@example.org"]')
    assert writer.get_text() == author_name
    assert "onmouseover" not in writer.attrs
    assert html.select_one("#page-summary script") is None
    assert html.select_one("code .git-page-authors") is not None
    assert "&literal={name}" in element(html, "#page-summary a")["href"]
    assert "{{ git_" not in html.get_text()


def test_uncommitted_edits_and_site_totals_refresh(tmp_path: Path) -> None:
    docs = repository(tmp_path)
    build(tmp_path)
    page = docs / "index.md"
    page.write_text(
        page.read_text(encoding="utf-8") + "An uncommitted line.\n",
        encoding="utf-8",
    )

    html = build(tmp_path)

    assert info(html)["page_authors"][-1]["name"] == "Not Committed Yet"

    # A commit changes authorship without changing the Markdown file.
    git(tmp_path, "add", "docs")
    git(
        tmp_path,
        "commit",
        "-qm",
        "Commit addition",
        name="Carol",
        email="carol@example.org",
    )
    html = build(tmp_path)

    assert [author["name"] for author in info(html)["page_authors"]] == [
        "Alice",
        "Bob",
        "Carol",
    ]

    # Removed pages must also be removed from site totals.
    (docs / "other.md").unlink()
    html = build(tmp_path)

    assert info(html)["page_authors"][0]["lines_all_pages"] == 5


def test_excluded_disabled_and_untracked_pages(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    docs = repository(tmp_path)
    (docs / "new.md").write_text("# New page\n", encoding="utf-8")

    html = build(tmp_path, "      exclude: ['other.md']\n")

    assert "has not been committed" in capfd.readouterr().err
    assert info(html)["page_authors"][0]["lines_all_pages"] == 5
    assert info(read(tmp_path / "site" / "other" / "index.html")) is None
    assert (
        info(read(tmp_path / "site" / "new" / "index.html"))["page_authors"]
        == []
    )

    html = build(tmp_path, "      enabled: false\n")

    assert info(html) is None
    assert "{{ git_page_authors }}" in html.get_text()
    assert element(html, "#page-summary").get_text() == "absent"


@pytest.mark.parametrize("missing_git", [False, True])
def test_missing_repository_or_git_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing_git: bool
) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index.md").write_text(
        "# Fallback\n\n{{ git_page_authors }}\n{{ git_site_authors }}\n",
        encoding="utf-8",
    )
    if missing_git:
        monkeypatch.setenv("PATH", str(tmp_path / "no-executables"))

    with pytest.raises(RuntimeError, match="fallback_to_empty"):
        build(tmp_path)

    html = build(
        tmp_path,
        "      fallback_to_empty: true\n      strict: false\n",
        strict=True,
    )

    assert info(html) is None
    assert "{{ git_" not in html.get_text()
    assert element(html, "#page-summary").get_text() == ""

    # No Git query is required for a disabled plugin.
    html = build(tmp_path, "      enabled: false\n")

    assert "{{ git_page_authors }}" in html.get_text()


def test_invalid_ignore_file_is_reported(tmp_path: Path) -> None:
    repository(tmp_path)

    with pytest.raises(RuntimeError, match=r"missing\.txt"):
        build(tmp_path, "      ignore_commits: missing.txt\n")


def test_shallow_repository_diagnostic_and_strict_mode(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "source"
    repository(source)
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", "--depth=1", source.as_uri(), str(clone))

    build(clone)

    assert "shallow repository" in capfd.readouterr().err

    with pytest.raises(RuntimeError, match="shallow repository"):
        build(clone, strict=True)

    build(clone, "      strict: false\n", strict=True)

    # Deepened history is used even when HEAD has not changed.
    git(clone, "fetch", "-q", "--unshallow")
    html = build(clone, strict=True)

    assert [author["name"] for author in info(html)["page_authors"]] == [
        "Alice",
        "Bob",
    ]


def test_worktree_and_literal_unicode_paths(tmp_path: Path) -> None:
    source = tmp_path / "source"
    repository(source)
    git(source, "mv", "docs/index.md", "docs/révision[1].md")
    git(source, "commit", "-qm", "Rename page")
    clone = tmp_path / "linked"
    git(source, "worktree", "add", "-q", "--detach", str(clone), "HEAD")
    # The build helper expects index.html, so a tracked index is restored.
    git(clone, "mv", "docs/révision[1].md", "docs/index.md")
    git(clone, "commit", "-qm", "Restore index")
    (clone / "docs" / "révision[1].md").write_text(
        "# Unicode\n", encoding="utf-8"
    )
    git(clone, "add", "docs")
    git(clone, "commit", "-qm", "Add Unicode page")

    html = build(clone)

    assert info(html)["page_authors"][0]["name"] == "Alice"
    assert (
        info(read(clone / "site" / "révision[1]" / "index.html"))[
            "page_authors"
        ][0]["name"]
        == "Alice"
    )


def test_generated_blog_pages_have_empty_page_authors(tmp_path: Path) -> None:
    docs = repository(tmp_path)
    posts = docs / "blog" / "posts"
    posts.mkdir(parents=True)
    (docs / "blog" / "index.md").write_text("# Blog\n", encoding="utf-8")
    (posts / "entry.md").write_text(
        "---\ndate: 2024-01-01\n---\n# Entry\n", encoding="utf-8"
    )
    git(tmp_path, "add", "docs")
    git(tmp_path, "commit", "-qm", "Add blog")

    build(
        tmp_path,
        plugins=(
            "  - git-authors\n  - blog:\n"
            "      categories: false\n      pagination: false\n"
        ),
    )

    archive = info(read(tmp_path / "site/blog/archive/2024/index.html"))
    assert archive["page_authors"] == []
    assert archive["site_authors"]


@pytest.mark.parametrize("enabled_on_serve", [True, False])
def test_serve_authorship_and_refresh(
    tmp_path: Path, enabled_on_serve: bool
) -> None:
    docs = repository(tmp_path)
    build(
        tmp_path, f"      enabled_on_serve: {str(enabled_on_serve).lower()}\n"
    )
    config = tmp_path / "mkdocs.yml"
    config.write_text(
        config.read_text(encoding="utf-8") + "dev_addr: 127.0.0.1:0\n",
        encoding="utf-8",
    )
    log_path = tmp_path / "serve.log"

    def wait_for(expected: str | None, *, ready: bool = False) -> None:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            output = tmp_path / "site" / "index.html"
            if output.is_file():
                data = info(read(output))
                names = (
                    None
                    if data is None
                    else [author["name"] for author in data["page_authors"]]
                )
                if (
                    names is None
                    if expected is None
                    else (names is not None and expected in names)
                ) and (
                    not ready
                    or "Serving " in log_path.read_text(encoding="utf-8")
                ):
                    return
            time.sleep(0.02)
        raise AssertionError(log_path.read_text(encoding="utf-8"))

    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "zensical",
                "serve",
                "--config-file",
                str(config),
            ],
            cwd=tmp_path,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for("Bob" if enabled_on_serve else None, ready=True)
            if enabled_on_serve:
                # Authorship is changed by a commit while the source
                # is retained.
                git(
                    tmp_path,
                    "commit",
                    "--amend",
                    "--no-edit",
                    "--reset-author",
                    "-q",
                    name="Carol",
                    email="carol@example.org",
                )
                (docs / "trigger.md").write_text(
                    "# Rebuild\n", encoding="utf-8"
                )

                wait_for("Carol")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def test_contribution_sorting_and_physical_source_repository(
    tmp_path: Path,
) -> None:
    main = tmp_path / "main"
    docs = repository(main)
    nested = tmp_path / "nested"
    nested.mkdir()
    git(nested, "init", "-q", "--template=")
    (nested / "page.md").write_text("# Nested\nFirst line.\n", encoding="utf-8")
    git(nested, "add", "page.md")
    git(
        nested,
        "commit",
        "-qm",
        "Create nested page",
        name="Zoe",
        email="zoe@example.org",
    )
    (nested / "page.md").write_text(
        "# Nested\nFirst line.\nAlice's line.\n", encoding="utf-8"
    )
    git(nested, "add", "page.md")
    git(nested, "commit", "-qm", "Update nested page")
    (docs / "nested.md").symlink_to(nested / "page.md")

    build(main, "      sort_authors_by: contribution\n")

    authors = info(read(main / "site" / "nested" / "index.html"))[
        "page_authors"
    ]
    assert [author["name"] for author in authors] == ["Zoe", "Alice"]
    assert authors[0]["lines"] == 2


def test_empty_and_fully_ignored_pages(tmp_path: Path) -> None:
    docs = repository(tmp_path)
    (docs / "empty.md").write_text("", encoding="utf-8")
    git(tmp_path, "add", "docs")
    git(tmp_path, "commit", "-qm", "Add empty page")

    html = build(
        tmp_path,
        "      ignore_authors: [alice@example.org, bob@example.org]\n",
        strict=True,
    )

    assert info(html)["page_authors"] == []
    assert info(html)["site_authors"] == []
    empty = info(read(tmp_path / "site" / "empty" / "index.html"))
    assert empty["page_authors"] == []
    assert empty["site_authors"] == []


def test_authors_and_revision_dates_can_be_enabled_together(
    tmp_path: Path,
) -> None:
    docs = repository(tmp_path)
    page = docs / "index.md"
    page.write_text(
        page.read_text(encoding="utf-8")
        + "\n{{ git_revision_date_localized }}\n",
        encoding="utf-8",
    )
    git(tmp_path, "add", "docs")
    git(tmp_path, "commit", "-qm", "Show revision date")

    # Uncommitted lines are attributed by blame while committed dates
    # are retained.
    page.write_text(
        page.read_text(encoding="utf-8") + "Uncommitted edit.\n",
        encoding="utf-8",
    )

    html = build(
        tmp_path,
        plugins=(
            "  - git-authors\n  - git-revision-date-localized:\n"
            "      type: iso_date\n"
        ),
    )

    assert (
        element(html, ".git-revision-date-localized-plugin-iso_date").get_text()
        == "2024-01-01"
    )
    assert "Not Committed Yet" in [
        author["name"] for author in info(html)["page_authors"]
    ]
    assert "Uncommitted edit." in html.get_text()
