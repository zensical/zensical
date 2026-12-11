// Copyright (c) 2025-2026 Zensical and contributors

// SPDX-License-Identifier: MIT
// All contributions are certified under the DCO

// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to
// deal in the Software without restriction, including without limitation the
// rights to use, copy, modify, merge, publish, distribute, sublicense, and/or
// sell copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:

// The above copyright notice and this permission notice shall be included in
// all copies or substantial portions of the Software.

// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NON-INFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
// FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
// IN THE SOFTWARE.

//! Shared read-only Git operations for compatibility plugins.
//!
//! Command execution, worktree discovery, and Git metadata paths are shared.
//! History selection, blame parsing, and caches are owned by each plugin.

use anyhow::{bail, Context, Result};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

/// Git is run without a shell, pager, interactive input, or optional locks.
pub(super) fn command(root: &Path) -> Command {
    let mut command = Command::new("git");
    command
        .arg("--no-pager")
        .arg("--literal-pathspecs")
        .arg("-C")
        .arg(root)
        .env("GIT_OPTIONAL_LOCKS", "0")
        .env("GIT_TERMINAL_PROMPT", "0")
        .stdin(Stdio::null());
    command
}

/// A filesystem path is converted for use as a Git file argument.
pub(super) fn file_argument(path: &Path) -> PathBuf {
    // Windows verbatim prefixes are rejected by Git's file validation.
    // Canonical paths are retained internally for source/root comparisons.
    #[cfg(windows)]
    {
        use std::path::{Component, Prefix};

        let mut components = path.components();
        if let Some(Component::Prefix(prefix)) = components.next() {
            let mut result = match prefix.kind() {
                Prefix::VerbatimDisk(drive) => {
                    PathBuf::from(format!("{}:", char::from(drive)))
                }
                Prefix::VerbatimUNC(server, share) => {
                    PathBuf::from(r"\\").join(server).join(share)
                }
                _ => return path.to_path_buf(),
            };
            result.push(components.as_path());
            return result;
        }
    }
    path.to_path_buf()
}

/// Successful command output is returned; Git failures are reported with stderr.
pub(super) fn output(root: &Path, args: &[&str]) -> Result<Vec<u8>> {
    let output = command(root)
        .args(args)
        .output()
        .context("unable to execute git")?;
    if !output.status.success() {
        bail!(
            "git {}: {}",
            args[0],
            String::from_utf8_lossy(&output.stderr).trim()
        );
    }
    Ok(output.stdout)
}

/// UTF-8 output is decoded with one trailing newline removed.
pub(super) fn text(root: &Path, args: &[&str]) -> Result<String> {
    let value = String::from_utf8(output(root, args)?)?;
    Ok(value.strip_suffix('\n').unwrap_or(&value).to_owned())
}

/// The containing repository is discovered through Git, including worktrees.
pub(super) fn discover(directory: &Path) -> Result<PathBuf> {
    let root =
        PathBuf::from(text(directory, &["rev-parse", "--show-toplevel"])?);

    // The canonical source's extended-length prefix on Windows must also
    // be used by the root so that relative source paths can be computed.
    root.canonicalize().with_context(|| {
        format!(
            "unable to canonicalize Git worktree root {}",
            root.display()
        )
    })
}

/// A worktree-aware Git metadata path is resolved.
pub(super) fn git_path(root: &Path, name: &str) -> Result<PathBuf> {
    text(
        root,
        &["rev-parse", "--path-format=absolute", "--git-path", name],
    )
    .map(PathBuf::from)
}

/// Shallow boundary bytes are retained for history cache invalidation.
pub(super) fn shallow_boundaries(root: &Path) -> Result<Vec<u8>> {
    Ok(fs::read(git_path(root, "shallow")?).unwrap_or_default())
}

#[cfg(all(test, windows))]
mod tests {
    use super::file_argument;
    use std::path::Path;

    #[test]
    fn converts_verbatim_file_arguments() {
        // Drive and UNC paths are accepted without a verbatim prefix by Git.
        for (input, expected) in [
            (r"\\?\C:\docs\ignored.txt", r"C:\docs\ignored.txt"),
            (
                r"\\?\UNC\server\share\docs\ignored.txt",
                r"\\server\share\docs\ignored.txt",
            ),
            (r"C:\docs\ignored.txt", r"C:\docs\ignored.txt"),
            (r"docs\ignored.txt", r"docs\ignored.txt"),
        ] {
            assert_eq!(file_argument(Path::new(input)), Path::new(expected));
        }
    }
}
