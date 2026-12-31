# Copyright (c) 2025-2026 Zensical and contributors
# SPDX-License-Identifier: MIT
# ruff: noqa: S314, S603, S607  # Generated XML and fixed Git test commands.

"""Feed output and page-selection compatibility tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from typing import TYPE_CHECKING

import pytest

import zensical
from tests.integration.helpers import wait_for_serve

if TYPE_CHECKING:
    from pathlib import Path


def _build(root: Path, config: str) -> Path:
    (root / "mkdocs.yml").write_text(config, encoding="utf-8")
    zensical.build(str(root / "mkdocs.yml"), {"clean": False, "strict": False})
    return root / "site"


def _titles(path: Path) -> list[str]:
    root = ET.parse(path).getroot()
    return [
        item.findtext("title") or "" for item in root.findall("./channel/item")
    ]


def _descriptions(site: Path) -> list[dict[str, str]]:
    """Read item descriptions from both formats and both date orderings."""
    feeds = []
    for kind in ("created", "updated"):
        path = site / f"feed_json_{kind}.json"
        items = json.loads(path.read_text("utf-8"))["items"]
        feeds.append({item["title"]: item["content_html"] for item in items})

        root = ET.parse(site / f"feed_rss_{kind}.xml").getroot()
        descriptions = {}
        for item in root.findall("./channel/item"):
            title = item.findtext("title") or ""
            descriptions[title] = item.findtext("description") or ""
        feeds.append(descriptions)
    return feeds


def test_created_updated_feeds_use_metadata_and_final_page_routes(
    tmp_path: Path,
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "---\ntitle: Home & News\ndate:\n  created: 2024-01-01\n"
        "  updated: 2024-04-01\ntags: [R&D]\n---\n# Home\n\nIntro.\n",
        encoding="utf-8",
    )
    (docs / "post.md").write_text(
        "---\ntitle: Post\ndate:\n  created: 2024-03-01\n"
        "  updated: 2024-03-02\nimage: logo.png\nrss:\n"
        "  feed_description: Feed only\n"
        "---\n# Post\n\nBody.\n",
        encoding="utf-8",
    )
    (docs / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (docs / "draft.md").write_text(
        "---\ndraft: true\ndate:\n  created: 2025-01-01\n---\n# Draft\n",
        encoding="utf-8",
    )
    site = _build(
        tmp_path,
        """site_name: Feed test
site_description: Site description
site_url: https://example.org/docs/
plugins:
  - rss:
      use_git: false
      categories: [tags]
      comments_path: '#comments'
      url_parameters: {utm_source: rss, a_campaign: summer}
      date_from_meta:
        as_creation: date.created
        as_update: date.updated
        default_timezone: Europe/Paris
""",
    )
    assert _titles(site / "feed_rss_created.xml") == ["Post", "Home & News"]
    assert _titles(site / "feed_rss_updated.xml") == ["Home & News", "Post"]
    root = ET.parse(site / "feed_rss_created.xml").getroot()
    home = root.findall("./channel/item")[1]
    assert home.findtext("category") == "R&D"
    assert home.findtext("pubDate") == "Mon, 01 Jan 2024 00:00:00 +0100"
    post = root.findall("./channel/item")[0]
    assert (
        post.findtext("link")
        == "https://example.org/docs/post/?utm_source=rss&a_campaign=summer"
    )
    assert (
        post.findtext("comments") == "https://example.org/docs/post/#comments"
    )
    enclosure = post.find("enclosure")
    assert enclosure is not None
    assert enclosure.attrib == {
        "url": "https://example.org/docs/logo.png",
        "type": "image/png",
        "length": "8",
    }
    created = json.loads((site / "feed_json_created.json").read_text("utf-8"))
    assert (
        created["items"][0]["url"]
        == "https://example.org/docs/post/?utm_source=rss&a_campaign=summer"
    )
    assert created["items"][0]["content_html"] == "Feed only"
    assert len(created["items"]) == 2
    assert (site / "rss.xsl").is_file()


@pytest.mark.parametrize("use_cards", [True, False])
def test_social_card_fallback(tmp_path: Path, use_cards: bool) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "logo.png").write_bytes(b"logo")
    for title, metadata in {
        "Home": "",
        "Image": "image: logo.png\n",
        "Illustration": "illustration: logo.png\n",
        "Excluded": "social: {cards: false}\n",
    }.items():
        name = "index" if title == "Home" else title.lower()
        (docs / f"{name}.md").write_text(
            f"---\ndate: 2024-01-01\n{metadata}---\n# {title}\n",
            encoding="utf-8",
        )

    # Use a local layout so rendering requires no external fonts or images.
    layouts = tmp_path / "layouts"
    layouts.mkdir()
    (layouts / "plain.yml").write_text(
        """tags:
  og:image: "{{ image.url }}"
size: { width: 320, height: 168 }
layers:
  - background: { color: "#123456" }
""",
        encoding="utf-8",
    )
    # Omitting the option exercises the upstream default.
    option = "" if use_cards else "use_material_social_cards: false"
    site = _build(
        tmp_path,
        f"""site_name: Feed test
site_url: https://example.org/docs/
plugins:
  - social:
      cards_layout: plain
      cards_dir: thumbnails
  - rss:
      use_git: false
      date_from_meta: {{as_creation: date, as_update: date}}
      {option}
""",
    )

    # The feed should use the same public URL as the page's social preview.
    card_url = "https://example.org/docs/thumbnails/index.png"
    assert f'property="og:image" content="{card_url}"' in (
        site / "index.html"
    ).read_text("utf-8")
    card_size = (site / "thumbnails/index.png").stat().st_size
    expected = {
        "Home": (card_url, card_size) if use_cards else None,
        "Image": ("https://example.org/docs/logo.png", 4),
        "Illustration": ("https://example.org/docs/logo.png", 4),
        "Excluded": None,
    }

    for kind in ("created", "updated"):
        feed = json.loads((site / f"feed_json_{kind}.json").read_text("utf-8"))
        images = {item["title"]: item["image"] for item in feed["items"]}
        root = ET.parse(site / f"feed_rss_{kind}.xml").getroot()
        enclosures = {
            item.findtext("title"): item.find("enclosure")
            for item in root.findall("./channel/item")
        }

        for title, image in expected.items():
            enclosure = enclosures[title]
            if image is None:
                assert images[title] is None
                assert enclosure is None
            else:
                url, size = image
                assert images[title] == url
                assert enclosure is not None
                assert enclosure.attrib == {
                    "url": url,
                    "type": "image/png",
                    "length": str(size),
                }


def test_multiple_instances_filter_and_retract_separate_feeds(
    tmp_path: Path,
) -> None:
    docs = tmp_path / "docs"
    (docs / "blog").mkdir(parents=True)
    (docs / "index.md").write_text(
        "---\ndate: 2024-01-01\n---\n# Home\n", encoding="utf-8"
    )
    (docs / "blog" / "one.md").write_text(
        "---\ndate: 2024-02-01\n---\n# One\n", encoding="utf-8"
    )
    config = """site_name: Feed test
site_description: Site description
site_url: https://example.org/
plugins:
  - rss:
      use_git: false
      date_from_meta: {as_creation: date, as_update: date}
  - rss:
      use_git: false
      date_from_meta: {as_creation: date, as_update: date}
      match_path: blog/.*
      feeds_filenames:
        rss_created: blog.xml
        rss_updated: blog-updated.xml
        json_created: blog.json
        json_updated: blog-updated.json
"""
    site = _build(tmp_path, config)
    assert _titles(site / "feed_rss_created.xml") == ["One", "Home"]
    assert _titles(site / "blog.xml") == ["One"]
    assert (
        json.loads((site / "blog.json").read_text("utf-8"))["items"][0]["title"]
        == "One"
    )
    assert (site / "rss.xsl").is_file()
    (docs / "blog" / "one.md").unlink()
    _build(tmp_path, config)
    assert _titles(site / "blog.xml") == []


def test_git_dates_follow_renamed_page_history(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    original = docs / "old.md"
    original.write_text("# Original\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "add", "docs/old.md"], check=True
    )
    author = {
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.org",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.org",
    }
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "add",
        ],
        check=True,
        env={
            **os.environ,
            **author,
            "GIT_AUTHOR_DATE": "2024-01-01T12:00:00+00:00",
            "GIT_COMMITTER_DATE": "2024-01-01T12:00:00+00:00",
        },
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "mv", "docs/old.md", "docs/new.md"],
        check=True,
    )
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "rename",
        ],
        check=True,
        env={
            **os.environ,
            **author,
            "GIT_AUTHOR_DATE": "2024-03-01T12:00:00+00:00",
            "GIT_COMMITTER_DATE": "2024-03-01T12:00:00+00:00",
        },
    )
    site = _build(
        tmp_path,
        """site_name: Git feed
site_description: Git dates
site_url: https://example.org/
plugins: [rss]
""",
    )
    items = json.loads((site / "feed_json_created.json").read_text("utf-8"))[
        "items"
    ]
    assert len(items) == 1
    assert items[0]["date_published"] == "2024-01-01T12:00:00+00:00"
    assert items[0]["date_modified"] == "2024-03-01T12:00:00+00:00"
    assert items[0]["tags"] is None


@pytest.mark.parametrize(
    ("shallow", "plugin", "warns"),
    [
        (True, "rss", True),
        (False, "rss", False),
        (True, "rss: {use_git: false}", False),
        (True, "rss: {enabled: false}", False),
        (
            True,
            "rss: {rss_feed_enabled: false, json_feed_enabled: false}",
            False,
        ),
    ],
)
def test_shallow_repository_warning(
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    shallow: bool,
    plugin: str,
    warns: bool,
) -> None:
    # Both pages share one history and need only one shallow-clone warning.
    source = tmp_path / "source"
    docs = source / "docs"
    docs.mkdir(parents=True)
    (docs / "index.md").write_text("# Home\n", encoding="utf-8")
    (docs / "post.md").write_text("# Post\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(source)], check=True)
    subprocess.run(["git", "-C", str(source), "add", "docs"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(source),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "Add pages",
        ],
        check=True,
    )

    # Clone through a file URL so Git honors the requested history depth.
    clone = tmp_path / "clone"
    depth = ["--depth=1"] if shallow else []
    subprocess.run(
        ["git", "clone", "-q", *depth, source.as_uri(), str(clone)], check=True
    )
    capfd.readouterr()

    _build(
        clone,
        f"""site_name: Feed test
site_url: https://example.org/
plugins:
  - {plugin}
""",
    )

    # Only an active feed using shallow Git history needs the diagnostic.
    stderr = capfd.readouterr().err
    assert stderr.count("WARNING -  rss: shallow repository") == int(warns)
    if warns:
        assert "feed dates derived from Git may be incorrect" in stderr
        assert "fetch-depth: 0" in stderr


def test_yaml_timestamp_keeps_explicit_offset(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "---\ndate: 2024-01-02T03:04:05+02:00\n---\n# Offset\n",
        encoding="utf-8",
    )
    site = _build(
        tmp_path,
        """site_name: Offset feed
site_description: Offset feed
site_url: https://example.org/
plugins:
  - rss:
      use_git: false
      date_from_meta:
        as_creation: date
        as_update: date
        default_timezone: UTC
""",
    )
    item = json.loads((site / "feed_json_created.json").read_text("utf-8"))[
        "items"
    ][0]
    assert item["date_published"] == "2024-01-02T03:04:05+02:00"


def test_date_only_metadata_uses_configured_time(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "---\ndate: 2024-03-31\n---\n# Date\n", encoding="utf-8"
    )
    site = _build(
        tmp_path,
        """site_name: Date feed
site_url: https://example.org/
plugins:
  - rss:
      use_git: false
      date_from_meta:
        as_creation: date
        as_update: date
        default_time: '09:30'
        default_timezone: Europe/Paris
""",
    )
    item = json.loads((site / "feed_json_created.json").read_text("utf-8"))[
        "items"
    ][0]
    assert item["date_published"] == "2024-03-31T09:30:00+02:00"


def test_full_content_omits_theme_heading_controls(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "---\ndate: 2024-01-01\n---\n# Heading\n\nComplete body.\n",
        encoding="utf-8",
    )
    site = _build(
        tmp_path,
        """site_name: Full feed
site_url: https://example.org/
plugins:
  - rss:
      use_git: false
      abstract_chars_count: -1
      date_from_meta: {as_creation: date, as_update: date}
""",
    )
    item = json.loads((site / "feed_json_created.json").read_text("utf-8"))[
        "items"
    ][0]
    assert item["content_html"] == (
        '<h1 id="heading">Heading</h1>\n<p>Complete body.</p>'
    )


@pytest.mark.parametrize("directory_urls", [True, False])
def test_rendered_abstracts(tmp_path: Path, directory_urls: bool) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "first.md").write_text("# First {#first}\n", encoding="utf-8")
    (docs / "image.svg").write_text("<svg/>", encoding="utf-8")

    # Definitions after the separator must still resolve in the excerpt.
    (docs / "post.md").write_text(
        "---\ntitle: Post\ndate: 2024-01-01\n---\n"
        "[First](first.md#first), [reference][later], [automatic][first].\n\n"
        "![Image](image.svg)\n\n"
        "!!! note\n    Render this admonition.\n\n"
        f"{'Keep this text. ' * 20}\n\n"
        "<!-- more -->\n\nHidden remainder.\n\n[later]: first.md#first\n",
        encoding="utf-8",
    )
    config = f"""site_name: Rendered abstracts
site_url: https://example.org/docs/
use_directory_urls: {str(directory_urls).lower()}
markdown_extensions: [admonition, attr_list]
plugins:
  - autorefs
  - rss:
      use_git: false
      match_path: post.md
      date_from_meta: {{as_creation: date, as_update: date}}
"""

    site = _build(tmp_path, config)
    feeds = _descriptions(site)
    route = "first/" if directory_urls else "first.html"
    target = f"https://example.org/docs/{route}"

    for feed in feeds:
        content = feed["Post"]
        assert content.count(f'href="{target}#first"') == 3
        assert 'src="https://example.org/docs/image.svg"' in content
        assert '<div class="admonition note">' in content
        assert "Render this admonition." in content
        assert "Keep this text. " * 19 in content
        assert "Hidden remainder" not in content
        assert "<!-- more -->" not in content

    # Rebuilding from cached Markdown must produce the same feed content.
    _build(tmp_path, config)

    assert _descriptions(site) == feeds


def test_abstract_visible_text_limit(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "first.md").write_text("# First\n", encoding="utf-8")
    (docs / "post.md").write_text(
        f"---\ntitle: Post\n---\n[**{'é' * 200}**](first.md)\n",
        encoding="utf-8",
    )

    site = _build(
        tmp_path,
        """site_name: Visible abstract limit
site_url: https://example.org/docs/
plugins:
  - rss:
      use_git: false
      match_path: post.md
""",
    )

    url = "https://example.org/docs/first/"
    text = "é" * 157 + "..."
    for feed in _descriptions(site):
        content = feed["Post"]
        assert content == f'<p><a href="{url}"><strong>{text}</strong></a></p>'


@pytest.mark.parametrize("separator", [True, False])
def test_partial_admonitions(tmp_path: Path, separator: bool) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    marker = "<!-- more -->" if separator else ""
    (docs / "post.md").write_text(
        "---\ntitle: Post\n---\nIntro.\n\n"
        f"!!! note\n    Partial {marker} {'content ' * 30}\n",
        encoding="utf-8",
    )

    site = _build(
        tmp_path,
        """site_name: Partial containers
site_url: https://example.org/
markdown_extensions: [admonition]
plugins:
  - rss: {use_git: false}
""",
    )

    for feed in _descriptions(site):
        assert feed["Post"] == "<p>Intro.</p>"


def test_incompatible_match_pattern_is_reported(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("# Home\n", encoding="utf-8")
    with pytest.raises(Exception, match="invalid rss match_path"):
        _build(
            tmp_path,
            """site_name: Pattern feed
site_url: https://example.org/
plugins:
  - rss: {match_path: '(?=index)'}
""",
        )


def test_blog_author_names(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    posts = docs / "blog" / "posts"
    posts.mkdir(parents=True)
    (docs / "index.md").write_text("# Home\n", encoding="utf-8")
    (docs / "blog" / ".authors.yml").write_text(
        "authors:\n  jane:\n    name: Jane Doe\n"
        "    email: jane@example.org\n    description: Writer\n"
        "    avatar: jane.png\n",
        encoding="utf-8",
    )
    (posts / "one.md").write_text(
        "---\ndate: 2024-01-01\nauthors: [jane]\n---\n# One\n",
        encoding="utf-8",
    )
    site = _build(
        tmp_path,
        """site_name: Blog feed
site_description: Blog dates
site_url: https://example.org/
theme: {name: material}
plugins:
  - blog:
      authors: true
      archive: false
      categories: false
  - rss:
      use_git: false
      match_path: blog/posts/.*
      date_from_meta: {as_creation: date, as_update: date}
""",
    )
    item = (
        ET.parse(site / "feed_rss_created.xml").getroot().find("./channel/item")
    )
    assert item is not None
    assert item.findtext("author") == "jane@example.org (Jane Doe)"
    assert item.findtext("link") == "https://example.org/blog/2024/01/01/one/"


def test_serve_updates_and_retracts_feed_entries(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "---\ndate: 2024-01-01\n---\n# Home\n", encoding="utf-8"
    )
    post = docs / "post.md"
    post.write_text("# Post\n", encoding="utf-8")
    config = tmp_path / "mkdocs.yml"
    config.write_text(
        """site_name: Live feed
site_description: Live feed
site_url: https://example.org/
dev_addr: 127.0.0.1:0
plugins:
  - rss:
      use_git: false
      date_from_meta: {as_creation: date, as_update: date}
""",
        encoding="utf-8",
    )
    log = (tmp_path / "serve.log").open("w+", encoding="utf-8")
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
    feed = tmp_path / "site" / "feed_rss_created.xml"
    json_feed = tmp_path / "site" / "feed_json_created.json"

    def wait_for(titles: list[str]) -> None:
        def matches() -> bool:
            try:
                content = json_feed.read_text(encoding="utf-8")
                items = json.loads(content)["items"]
                json_titles = [item["title"] for item in items]
                return _titles(feed) == titles and json_titles == titles
            except (FileNotFoundError, json.JSONDecodeError, ET.ParseError):
                return False

        wait_for_serve(
            matches,
            process,
            lambda: (tmp_path / "serve.log").read_text(encoding="utf-8"),
        )

    try:
        wait_for(["Post", "Home"])
        before = ET.parse(feed).getroot()
        original_build_date = before.findtext("./channel/lastBuildDate")
        assert before.findtext("./channel/item/pubDate") == original_build_date
        original_json_date = json.loads(json_feed.read_text(encoding="utf-8"))[
            "items"
        ][0]["date_published"]
        time.sleep(1.05)
        post.write_text("# Revised\n", encoding="utf-8")
        wait_for(["Revised", "Home"])
        after = ET.parse(feed).getroot()
        revised_build_date = after.findtext("./channel/lastBuildDate")
        assert revised_build_date != original_build_date
        assert after.findtext("./channel/item/pubDate") == revised_build_date
        revised_json_date = json.loads(json_feed.read_text(encoding="utf-8"))[
            "items"
        ][0]["date_published"]
        assert revised_json_date != original_json_date
        post.unlink()
        wait_for(["Home"])
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        log.close()
