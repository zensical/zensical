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

"""Check build completion and error reporting during file discovery."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path


def _write_project(root: Path) -> None:
    """Create a project with a page and a custom template."""
    docs = root / "docs"
    docs.mkdir()
    (docs / "index.md").write_text("# Complete page\n", encoding="utf-8")

    overrides = root / "overrides"
    overrides.mkdir()
    (overrides / "main.html").write_text(
        "<html><body>{{ page.content | safe }}</body></html>",
        encoding="utf-8",
    )
    (root / "zensical.toml").write_text(
        '[project]\nsite_name = "Discovery"\n'
        '[project.theme]\ncustom_dir = "overrides"\n',
        encoding="utf-8",
    )


def _build(root: Path) -> subprocess.CompletedProcess[str]:
    """Build the project and capture its exit status and diagnostics."""
    return subprocess.run(
        [sys.executable, "-m", "zensical", "build", "--clean", "--strict"],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=15,
        check=False,
    )


@pytest.mark.skipif(os.name != "posix", reason="POSIX filenames are required")
@pytest.mark.parametrize(
    "filename",
    [b"bad\\name.txt", b"bad\xff.txt", b"C:asset.txt"],
    ids=["backslash", "non-utf8", "drive-prefix"],
)
def test_build_reports_invalid_source_filename(
    tmp_path: Path,
    filename: bytes,
) -> None:
    _write_project(tmp_path)

    # An invalid asset name is placed beside a valid Markdown page.
    path = os.fsencode(tmp_path / "docs") + b"/" + filename
    with open(path, "wb") as stream:
        stream.write(b"Asset\n")

    result = _build(tmp_path)

    # Discovery failure must be reported instead of successful empty output.
    assert result.returncode != 0, result.stdout
    assert "invalid source path" in result.stdout, result.stdout


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions are required")
@pytest.mark.parametrize(
    "directory",
    ["docs", "docs/locked"],
    ids=["root", "child"],
)
def test_build_reports_unreadable_directory(
    tmp_path: Path,
    directory: str,
) -> None:
    _write_project(tmp_path)
    locked = tmp_path / directory
    locked.mkdir(exist_ok=True)
    (locked / "hidden.md").write_text("# Unreadable page\n", encoding="utf-8")

    # A recursive scan is blocked until the permissions are restored.
    original_mode = stat.S_IMODE(locked.stat().st_mode)
    locked.chmod(0)
    try:
        if os.access(locked, os.R_OK | os.X_OK):
            pytest.skip("Directory permissions can be bypassed by this user")
        result = _build(tmp_path)
    finally:
        locked.chmod(original_mode)

    # Missing documentation must be reported even if theme assets were built.
    assert result.returncode != 0, result.stdout
    assert "Permission denied" in result.stdout, result.stdout


@pytest.mark.skipif(sys.platform != "linux", reason="IN_ATTRIB requires Linux")
@pytest.mark.parametrize("metadata", ["hardlink", "timestamp", "permissions"])
def test_build_completes_after_template_metadata_changes(
    tmp_path: Path,
    metadata: str,
) -> None:
    _write_project(tmp_path)
    template = tmp_path / "overrides/main.html"
    original = template.read_bytes()
    original_stat = template.stat()
    original_mode = stat.S_IMODE(original_stat.st_mode)
    alias = tmp_path / "template-alias"
    log_path = tmp_path / "build.log"

    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "zensical", "build", "--clean", "--strict"],
            cwd=tmp_path,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 15
            while True:
                messages = log_path.read_text(encoding="utf-8")
                if "Build started" in messages:
                    break
                assert process.poll() is None, messages
                assert time.monotonic() < deadline, messages
                time.sleep(0.001)

            # Only metadata is changed during initial discovery. Hardlink
            # changes outside the theme reproduce concurrent UV installations.
            for iteration in range(50):
                if metadata == "hardlink":
                    os.link(template, alias)
                    alias.unlink()
                elif metadata == "timestamp":
                    timestamp = original_stat.st_mtime + iteration + 1
                    os.utime(template, (original_stat.st_atime, timestamp))
                else:
                    mode = original_mode
                    if iteration % 2:
                        mode ^= stat.S_IXUSR
                    template.chmod(mode)
                time.sleep(0.002)

            process.wait(timeout=15)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            template.chmod(original_mode)

    messages = log_path.read_text(encoding="utf-8")

    # A complete page must be produced despite changes unrelated to content.
    assert template.read_bytes() == original
    if metadata == "hardlink":
        assert template.stat().st_mtime_ns == original_stat.st_mtime_ns
    assert process.returncode == 0, messages
    output = tmp_path / "site/index.html"
    assert output.is_file(), messages
    assert "Complete page" in output.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def inotify_failure_library(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Compile a Linux preload library that injects watcher failures."""
    if sys.platform != "linux":
        pytest.skip("inotify failure injection requires Linux")
    compiler = shutil.which("cc")
    if compiler is None:
        pytest.skip("A C compiler is required for failure injection")

    directory = tmp_path_factory.mktemp("inotify_failure")
    source = directory / "failure.c"
    source.write_text(
        r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

int inotify_add_watch(int fd, const char *path, uint32_t mask) {
    const char *failure = getenv("ZENSICAL_TEST_INOTIFY_FAILURE");
    if (failure && (!strcmp(failure, "watch-all") ||
        (!strcmp(failure, "watch-docs") && strstr(path, "/docs")))) {
        errno = ENOSPC;
        return -1;
    }
    int (*real_watch)(int, const char *, uint32_t) =
        dlsym(RTLD_NEXT, "inotify_add_watch");
    return real_watch(fd, path, mask);
}

int inotify_init1(int flags) {
    const char *failure = getenv("ZENSICAL_TEST_INOTIFY_FAILURE");
    if (failure && !strcmp(failure, "init")) {
        errno = EMFILE;
        return -1;
    }
    int (*real_init)(int) = dlsym(RTLD_NEXT, "inotify_init1");
    return real_init(flags);
}
""",
        encoding="utf-8",
    )
    library = directory / "failure.so"
    command = [
        compiler,
        "-shared",
        "-fPIC",
        "-o",
        str(library),
        str(source),
        "-ldl",
    ]
    subprocess.run(  # noqa: S603
        command,
        check=True,
        capture_output=True,
    )
    return library


@pytest.mark.parametrize("failure", ["watch-all", "watch-docs", "init"])
def test_build_reports_inotify_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    inotify_failure_library: Path,
    failure: str,
) -> None:
    _write_project(tmp_path)

    # Watcher failures are injected without changes to host limits.
    monkeypatch.delenv("ZENSICAL_POLL_WATCHER", raising=False)
    monkeypatch.setenv("LD_PRELOAD", str(inotify_failure_library))
    monkeypatch.setenv("ZENSICAL_TEST_INOTIFY_FAILURE", failure)

    result = _build(tmp_path)

    # A failed watch must not be reported as a successful build.
    assert result.returncode != 0, result.stdout
    assert "Notify error:" in result.stdout, result.stdout
    assert "Build finished" not in result.stdout, result.stdout
    assert "panicked" not in result.stdout, result.stdout
    assert "Watcher disconnected" not in result.stdout, result.stdout
    if failure == "init":
        assert "Too many open files" in result.stdout, result.stdout
    else:
        assert "OS file watch limit reached" in result.stdout, result.stdout
        if failure == "watch-docs":
            assert str(tmp_path / "docs") in result.stdout, result.stdout


@pytest.mark.parametrize("failure", ["watch-all", "watch-docs", "init"])
def test_serve_reports_inotify_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    inotify_failure_library: Path,
    failure: str,
) -> None:
    _write_project(tmp_path)
    monkeypatch.delenv("ZENSICAL_POLL_WATCHER", raising=False)
    monkeypatch.setenv("LD_PRELOAD", str(inotify_failure_library))
    monkeypatch.setenv("ZENSICAL_TEST_INOTIFY_FAILURE", failure)

    command = [
        sys.executable,
        "-m",
        "zensical",
        "serve",
        "--dev-addr",
        "127.0.0.1:0",
    ]
    result = subprocess.run(  # noqa: S603
        command,
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=15,
        check=False,
    )

    # The cause must be reported without a panic or restart.
    assert result.returncode != 0, result.stdout
    assert "Notify error:" in result.stdout, result.stdout
    assert "panicked" not in result.stdout, result.stdout
    assert "Watcher disconnected" not in result.stdout, result.stdout
    if failure == "init":
        assert "Too many open files" in result.stdout, result.stdout
    else:
        assert "OS file watch limit reached" in result.stdout, result.stdout
        if failure == "watch-docs":
            assert str(tmp_path / "docs") in result.stdout, result.stdout


def test_empty_docs_directory_completes(tmp_path: Path) -> None:
    _write_project(tmp_path)
    (tmp_path / "docs/index.md").unlink()

    result = _build(tmp_path)

    # An empty directory is a successful scan, unlike an unreadable directory.
    assert result.returncode == 0, result.stdout
    assert "Build finished" in result.stdout, result.stdout
