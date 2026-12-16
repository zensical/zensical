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

"""Test preview server addresses, restarts, and proxy requests."""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
from http.client import HTTPConnection
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

import pytest

from tests.integration.helpers import wait_for_serve

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "dev_addr",
    ["127.0.0.1:0", "127.0.0.1:00", "[::1]:0", "localhost:0"],
)
@pytest.mark.parametrize("from_config", [False, True])
@pytest.mark.parametrize("open_browser", [False, True])
def test_serve_advertises_reachable_ephemeral_ports(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dev_addr: str,
    from_config: bool,
    open_browser: bool,
) -> None:
    """Connect to every URL advertised for an ephemeral port."""
    host = dev_addr.rsplit(":", 1)[0].strip("[]")
    resolved = socket.getaddrinfo(host, 0, type=socket.SOCK_STREAM)
    expected_hosts = {addr[0] for _, _, _, _, addr in resolved}

    # The IPv6 cases are skipped if the loopback interface is unavailable.
    if "::1" in expected_hosts:
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as probe:
                probe.bind(("::1", 0))
        except OSError:
            pytest.skip("IPv6 loopback is unavailable")

    # The address is supplied through either configuration or the CLI.
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("# Ephemeral port test\n", encoding="utf-8")
    config = tmp_path / "zensical.toml"
    configured_addr = dev_addr if from_config else "127.0.0.1:8000"
    config.write_text(
        f"""[project]
site_name = "Test"
dev_addr = "{configured_addr}"
""",
        encoding="utf-8",
    )
    command = [
        sys.executable,
        "-m",
        "zensical",
        "serve",
        "--config-file",
        str(config),
    ]
    if not from_config:
        command.extend(["--dev-addr", dev_addr])

    # On Linux, browser launches can be captured through the BROWSER variable.
    opened_url = tmp_path / "opened-url"
    if open_browser:
        if sys.platform != "linux":
            pytest.skip("Browser capture requires Linux")
        browser = tmp_path / "browser"
        browser.write_text(
            r"""#!/bin/sh
printf '%s\n' "$1" > "$ZENSICAL_TEST_OPENED_URL"
""",
            encoding="utf-8",
        )
        browser.chmod(0o755)
        monkeypatch.setenv("BROWSER", str(browser))
        monkeypatch.setenv("ZENSICAL_TEST_OPENED_URL", str(opened_url))
        command.append("--open")

    # Output is captured until the initial build and browser launch complete.
    log_path = tmp_path / "serve.log"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(  # noqa: S603
            command, cwd=tmp_path, stdout=log, stderr=subprocess.STDOUT
        )
        try:
            page = tmp_path / "site/index.html"
            wait_for_serve(
                lambda: (
                    "Ephemeral port test" in page.read_text()
                    and (
                        not open_browser or bool(opened_url.read_text().strip())
                    )
                ),
                process,
                log_path.read_text,
            )
            output = log_path.read_text(encoding="utf-8")

            # Every resolved address must have a concrete, reachable URL.
            urls = re.findall(
                r"^Serving .+ on (http://\S+)$", output, re.MULTILINE
            )
            assert len(urls) == len(expected_hosts), output
            assert {urlsplit(url).hostname for url in urls} == expected_hosts
            if open_browser:
                # A trailing slash may be added by the browser launcher.
                browser_url = opened_url.read_text(encoding="utf-8").strip()
                assert browser_url.rstrip("/") == urls[0]
            opener = build_opener(ProxyHandler({}))
            for url in urls:
                assert urlsplit(url).port != 0
                with opener.open(url, timeout=5) as response:
                    assert response.status == 200
                    assert b"Ephemeral port test" in response.read()
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


@pytest.mark.parametrize(
    "changed_file",
    ["zensical.toml", "src/project/__init__.py"],
)
def test_serve_restarts_after_configuration_or_source_changes(
    tmp_path: Path, changed_file: str
) -> None:
    """Keep serving updated pages on the same port after repeated restarts."""
    # Each replacement server must reuse the old listener's address.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text(
        "# API reference\n\n::: project\n", encoding="utf-8"
    )
    source = tmp_path / "src/project/__init__.py"
    source.parent.mkdir(parents=True)
    source.write_text('"""Source revision 0."""\n', encoding="utf-8")
    source_mtime = source.stat().st_mtime

    config = tmp_path / "zensical.toml"
    config_template = (
        '[project]\nsite_name = "Configuration revision {revision}"\n'
        f'dev_addr = "127.0.0.1:{port}"\n'
        "[project.plugins.mkdocstrings.handlers.python]\n"
        'paths = ["src"]\n'
    )
    config.write_text(config_template.format(revision=0), encoding="utf-8")

    command = [sys.executable, "-m", "zensical", "serve"]
    log_path = tmp_path / "serve.log"
    page = tmp_path / "site/index.html"
    opener = build_opener(ProxyHandler({}))
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(  # noqa: S603
            command, cwd=tmp_path, stdout=log, stderr=subprocess.STDOUT
        )
        try:
            wait_for_serve(
                lambda: "Source revision 0" in page.read_text(),
                process,
                log_path.read_text,
            )

            # Every edit must rebuild the page and serve its updated content.
            for revision in range(1, 6):
                if changed_file == "zensical.toml":
                    config.write_text(
                        config_template.format(revision=revision),
                        encoding="utf-8",
                    )
                    expected = f"Configuration revision {revision}"
                else:
                    source.write_text(
                        f'"""Source revision {revision}."""\n', encoding="utf-8"
                    )
                    # Source cache keys use timestamps rounded to whole seconds.
                    mtime = source_mtime + revision
                    os.utime(source, (mtime, mtime))
                    expected = f"Source revision {revision}"

                wait_for_serve(
                    lambda expected=expected: expected in page.read_text(),
                    process,
                    log_path.read_text,
                )
                url = f"http://127.0.0.1:{port}"
                with opener.open(url, timeout=5) as response:
                    assert response.status == 200
                    assert expected.encode() in response.read()
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


@pytest.mark.parametrize("bind", ["127.0.0.1", "0.0.0.0"])  # noqa: S104
def test_serve_accepts_external_origin_with_path_prefix(
    tmp_path: Path, bind: str
) -> None:
    """Serve a prefixed preview through an HTTPS proxy's browser origin."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("# Preview page\n", encoding="utf-8")
    config = tmp_path / "zensical.toml"
    config.write_text(
        "[project]\n"
        'site_name = "Test"\n'
        'site_url = "https://docs.example.test/preview/"\n'
        f'dev_addr = "{bind}:0"\n',
        encoding="utf-8",
    )

    command = [
        sys.executable,
        "-m",
        "zensical",
        "serve",
        "--config-file",
        str(config),
        "--external-origin",
        "https://docs.example.test",
    ]
    log_path = tmp_path / "serve.log"
    page = tmp_path / "site/index.html"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(  # noqa: S603
            command, cwd=tmp_path, stdout=log, stderr=subprocess.STDOUT
        )
        try:
            wait_for_serve(
                page.exists,
                process,
                log_path.read_text,
            )
            output = log_path.read_text(encoding="utf-8")
            match = re.search(
                rf"^Serving .+ on http://{re.escape(bind)}:(\d+)$",
                output,
                re.MULTILINE,
            )
            assert match, output
            port = int(match.group(1))

            def request(host: str, origin: str | None = None) -> int:
                connection = HTTPConnection("127.0.0.1", port, timeout=5)
                headers = {"Host": host}
                if origin is not None:
                    headers.update(
                        {
                            "Connection": "Upgrade",
                            "Upgrade": "websocket",
                            "Origin": origin,
                            "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
                            "Sec-WebSocket-Version": "13",
                        }
                    )
                try:
                    connection.request("GET", "/preview/", headers=headers)
                    response = connection.getresponse()
                    return response.status
                finally:
                    connection.close()

            assert request("docs.example.test") == 200
            assert (
                request("docs.example.test", "https://docs.example.test") == 101
            )
            assert (
                request("docs.example.test", "http://docs.example.test") == 400
            )
            assert request("other.example.test") == 400
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
