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

//! Read-only blame queries for physical documentation sources.

use anyhow::{bail, Context, Result};
use std::collections::BTreeMap;
use std::path::Path;

use super::super::git::{command, file_argument, output};

/// Surviving source lines attributed to one identity.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Author {
    pub name: String,
    pub email: String,
    pub lines: u64,
    pub timestamp: i64,
    pub timezone: String,
}

/// Page-local counts before presentation filters are applied.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Blame {
    pub authors: BTreeMap<String, Author>,
    pub total: u64,
}

/// Current worktree contents are blamed; untracked files are returned separately.
pub fn query(
    root: &Path, source: &Path, ignore: Option<&Path>, count_empty: bool,
    ignored_authors: &[String], add_co_authors: bool,
) -> Result<Option<Blame>> {
    let source = source.strip_prefix(root)?;
    let tracked = command(root)
        .args(["ls-files", "--error-unmatch", "--"])
        .arg(source)
        .output()
        .context("unable to execute git")?;
    if !tracked.status.success() {
        return Ok(None);
    }
    let mut git = command(root);
    // The configured global ignore file is cleared so only the plugin's
    // ignore_commits file is used. Whitespace changes are ignored upstream.
    git.args([
        "-c",
        "blame.ignoreRevsFile=",
        "blame",
        "--line-porcelain",
        "-w",
    ]);
    if let Some(ignore) = ignore {
        git.arg("--ignore-revs-file").arg(file_argument(ignore));
    }
    let output = git
        .arg("--")
        .arg(source)
        .output()
        .context("unable to execute git")?;
    if !output.status.success() {
        bail!(
            "git-authors: unable to blame {}: {}",
            source.display(),
            String::from_utf8_lossy(&output.stderr).trim()
        );
    }
    let data = String::from_utf8_lossy(&output.stdout);
    let mut blame = Blame::default();
    let mut author = Author::default();
    let mut hash = String::new();
    let mut co_authors = BTreeMap::<String, Vec<(String, String)>>::new();
    for line in data.lines() {
        if let Some(content) = line.strip_prefix('\t') {
            if !count_empty && content.is_empty() {
                continue;
            }
            let ignored = |email: &str| {
                ignored_authors
                    .iter()
                    .any(|value| value.eq_ignore_ascii_case(email))
            };
            if !ignored(&author.email) {
                add(&mut blame, &author);
                blame.total += 1;
            }
            // Co-authors are credited with the same lines, while the source
            // line denominator is retained as in mkdocs-git-authors-plugin.
            if add_co_authors && !hash.bytes().all(|byte| byte == b'0') {
                if !co_authors.contains_key(&hash) {
                    co_authors.insert(hash.clone(), trailers(root, &hash)?);
                }
                for (name, email) in &co_authors[&hash] {
                    if email != &author.email && !ignored(email) {
                        add(
                            &mut blame,
                            &Author {
                                name: name.clone(),
                                email: email.clone(),
                                ..author.clone()
                            },
                        );
                    }
                }
            }
        } else if let Some(value) = line.strip_prefix("author ") {
            author.name = value.into();
        } else if let Some(value) = line.strip_prefix("author-mail ") {
            author.email = value
                .trim_start_matches('<')
                .trim_end_matches('>')
                .to_lowercase();
        } else if let Some(value) = line.strip_prefix("author-time ") {
            author.timestamp =
                value.parse().context("invalid Git author timestamp")?;
        } else if let Some(value) = line.strip_prefix("author-tz ") {
            author.timezone = value.into();
        } else if let Some(value) = line.split_whitespace().next()
            && (value.len() == 40 || value.len() == 64)
            && value.bytes().all(|byte| byte.is_ascii_hexdigit())
        {
            hash = value.into();
            author = Author::default();
        }
    }
    Ok(Some(blame))
}

fn add(blame: &mut Blame, author: &Author) {
    let entry = blame
        .authors
        .entry(author.email.clone())
        .or_insert_with(|| Author { lines: 0, ..author.clone() });
    entry.lines += 1;
    if author.timestamp > entry.timestamp {
        entry.timestamp = author.timestamp;
        entry.timezone.clone_from(&author.timezone);
    }
}

fn trailers(root: &Path, hash: &str) -> Result<Vec<(String, String)>> {
    let message = output(root, &["show", "-s", "--format=%B", hash, "--"])?;
    let mut authors = BTreeMap::new();
    for line in String::from_utf8_lossy(&message).lines() {
        let Some((key, value)) = line.split_once(':') else {
            continue;
        };
        if !key.eq_ignore_ascii_case("Co-authored-by") {
            continue;
        }
        let Some((name, email)) = value.trim().rsplit_once(" <") else {
            continue;
        };
        let Some(email) = email.strip_suffix('>') else {
            continue;
        };
        if !name.is_empty() && !email.is_empty() {
            authors.insert(email.to_lowercase(), name.to_owned());
        }
    }
    let mut mapped = BTreeMap::new();
    for (email, name) in authors {
        // Mailmap identities are also applied to trailers so a co-author
        // cannot be counted twice under a canonical and an alias email.
        let contact = output(
            root,
            &["check-mailmap", "--", &format!("{name} <{email}>")],
        )?;
        let contact = String::from_utf8_lossy(&contact);
        let (name, email) = contact
            .trim()
            .rsplit_once(" <")
            .context("invalid Git mailmap contact")?;
        let email = email
            .strip_suffix('>')
            .context("invalid Git mailmap email")?;
        mapped.insert(email.to_lowercase(), name.to_owned());
    }
    Ok(mapped
        .into_iter()
        .map(|(email, name)| (name, email))
        .collect())
}
