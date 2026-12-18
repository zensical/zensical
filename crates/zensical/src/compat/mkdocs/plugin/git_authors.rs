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

//! Native mkdocs-git-authors-plugin compatibility.
//!
//! Surviving worktree lines are counted through Git blame. Page and site facts
//! are resolved before Markdown caching; placeholders are replaced after
//! Markdown rendering, before shared HTML visitors are run. Git state is
//! refreshed on content rebuilds, without watching or modifying repositories.

use anyhow::{bail, Context, Result};
use html_escape::{encode_double_quoted_attribute, encode_text};
use regex::{Captures, Regex};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use std::path::PathBuf;
use std::sync::{Arc, Mutex, OnceLock};
use zrx::id::Id;
use zrx::stream::function::Collection;
use zrx::stream::{concurrent, Key, Stream, Value};

use crate::config::{plugins::GitAuthorsPluginConfig, Config};
use crate::structure::dynamic::Dynamic;
use crate::structure::page::{PageDescriptor, PageOrigin};
use crate::watcher::Source;

use super::{exclude::Pattern, git as repository};

mod git;
use git::{Author, Blame};

/// Blame queries and presentation are configured for one workflow.
#[derive(Clone, Debug)]
pub struct GitAuthors {
    config: Config,
    settings: GitAuthorsPluginConfig,
    excluded: Arc<Vec<Pattern>>,
    strict: bool,
}

/// Repository discovery is shared by concurrent pages within one rebuild.
#[derive(Clone, Debug, Default)]
struct Revision {
    directories: Arc<Mutex<BTreeMap<PathBuf, Result<PathBuf, String>>>>,
    repositories: Arc<Mutex<BTreeSet<PathBuf>>>,
}
impl Value for Revision {}

#[derive(Clone, Debug, PartialEq, Eq)]
struct Facts {
    source: String,
    blame: Option<Blame>,
    fallback: bool,
}
impl Value for Facts {}

/// The full index is shared because a clone is retained per page by `product`.
#[derive(Clone, Debug)]
struct SharedIndex(Arc<Index>);
impl Value for SharedIndex {}

#[derive(Debug, Default)]
struct Index {
    pages: BTreeMap<String, Blame>,
    site: Blame,
    fallback: BTreeSet<String>,
    site_info: Vec<(String, Dynamic)>,
    site_summary: Option<Dynamic>,
}

impl GitAuthors {
    /// Validated settings are retained without importing the Python plugin.
    pub fn new(config: &Config, strict: bool, serve: bool) -> Result<Self> {
        let mut settings = config.project.plugins.git_authors.config.clone();
        settings.enabled &= !serve || settings.enabled_on_serve;
        let excluded = if settings.enabled {
            settings
                .exclude
                .iter()
                .map(|pattern| Pattern::compile(pattern))
                .collect::<Result<_>>()?
        } else {
            Vec::new()
        };
        Ok(Self {
            config: config.clone(),
            settings,
            excluded: Arc::new(excluded),
            strict,
        })
    }

    /// Page counts are aggregated before summaries and template data are added.
    pub fn setup(
        &self, pages: &Stream<Id, PageDescriptor>, sources: &Stream<Id, Source>,
    ) -> Stream<Id, PageDescriptor> {
        if !self.settings.enabled {
            return pages.clone();
        }
        // A new revision is supplied for each content rebuild so retained
        // pages are refreshed after commits, mailmap edits, or branch changes.
        let revision = sources.reduce(|_: &dyn Collection<Key<Id>, Source>| {
            Some(Revision::default())
        });
        let plugin = self.clone();
        let facts = pages.product(&revision).map(concurrent(
            10,
            move |page: &PageDescriptor, revision: &Revision| {
                plugin.facts(page, revision)
            },
        ));
        let plugin = self.clone();
        let index =
            facts.reduce(move |facts: &dyn Collection<Key<Id>, Facts>| {
                let mut index = Index::default();
                for facts in facts.values() {
                    if let Some(blame) = &facts.blame {
                        index.pages.insert(facts.source.clone(), blame.clone());
                    }
                    if facts.fallback {
                        index.fallback.insert(facts.source.clone());
                    }
                }
                // Stable source order is used to select names for identities
                // encountered under several spellings with the same email.
                for blame in index.pages.values() {
                    index.site.total += blame.total;
                    for (email, author) in &blame.authors {
                        let entry = index
                            .site
                            .authors
                            .entry(email.clone())
                            .or_insert_with(|| Author {
                                lines: 0,
                                ..author.clone()
                            });
                        entry.lines += author.lines;
                    }
                }
                let authors = plugin.sorted(&index.site, false);
                let empty = Blame::default();
                let info = Self::info(&authors, &empty, &index.site)
                    .expect("site authorship counts fit in template integers");
                index.site_info = authors
                    .iter()
                    .zip(info)
                    .map(|(author, value)| {
                        (author.email.clone(), Dynamic::Shared(Arc::new(value)))
                    })
                    .collect();
                index.site_summary =
                    Some(Dynamic::Shared(Arc::new(Dynamic::String(
                        plugin.site_summary(&authors, index.site.total),
                    ))));
                Some(SharedIndex(Arc::new(index)))
            });
        let plugin = self.clone();
        pages.product(&index).map(
            move |page: &PageDescriptor, index: &SharedIndex| {
                plugin.apply(page, &index.0)
            },
        )
    }

    fn facts(
        &self, page: &PageDescriptor, revision: &Revision,
    ) -> Result<Facts> {
        let source = page.document.source.as_str();
        let mut facts = Facts {
            source: source.into(),
            blame: None,
            fallback: false,
        };
        if self.excluded.iter().any(|pattern| pattern.matches(source)) {
            return Ok(facts);
        }
        if matches!(page.origin, PageOrigin::Generated { .. })
            || self.config.api.files.contains_key(&page.document.source)
        {
            facts.blame = Some(Blame::default());
            return Ok(facts);
        }
        let path = self
            .config
            .docs_root()
            .as_path()
            .join(source)
            .canonicalize()
            .with_context(|| format!("git-authors: unable to read {source}"))?;
        let directory = path.parent().context("source parent")?;
        let root = revision
            .directories
            .lock()
            .expect("Git discovery lock")
            .entry(directory.to_owned())
            .or_insert_with(|| {
                repository::discover(directory)
                    .map_err(|error| format!("{error:#}"))
            })
            .clone();
        let root = match root {
            Ok(root) => root,
            Err(error) if self.settings.fallback_to_empty => {
                self.diagnostic(&format!("{source}: {error}; fallback_to_empty is enabled"))?;
                facts.fallback = true;
                return Ok(facts);
            }
            Err(error) => bail!("git-authors: {source}: {error}; fallback_to_empty can be enabled to use empty authors"),
        };
        if revision
            .repositories
            .lock()
            .expect("Git repository lock")
            .insert(root.clone())
            && !repository::shallow_boundaries(&root)?.is_empty()
        {
            self.diagnostic(&format!(
                "shallow repository {}; available authorship may be incomplete",
                root.display()
            ))?;
        }
        let ignore = (!self.settings.ignore_commits.is_empty()).then(|| {
            self.config
                .path
                .parent()
                .expect("configuration parent")
                .join(&self.settings.ignore_commits)
        });
        facts.blame = if let Some(blame) = git::query(
            &root,
            &path,
            ignore.as_deref(),
            self.settings.count_empty_lines,
            &self.settings.ignore_authors,
            self.settings.add_co_authors,
        )? {
            Some(blame)
        } else {
            self.diagnostic(&format!(
                "{source} has not been committed yet; lines are not counted"
            ))?;
            Some(Blame::default())
        };
        Ok(facts)
    }

    fn apply(
        &self, page: &PageDescriptor, index: &Index,
    ) -> Result<PageDescriptor> {
        let mut page = page.clone();
        let source = page.document.source.as_str();
        if index.fallback.contains(source) {
            // Empty placeholders are supplied on fallback, while git_info is
            // omitted as in the upstream on_page_context handler.
            for name in ["git_page_authors", "git_site_authors"] {
                page.variables
                    .insert(name.into(), Dynamic::String(String::new()));
            }
            return Ok(page);
        }
        let Some(blame) = index.pages.get(source) else {
            return Ok(page);
        };
        let authors = self.sorted(blame, true);
        page.variables.insert(
            "git_page_authors".into(),
            Dynamic::String(self.page_summary(&authors, blame.total)),
        );
        page.variables.insert(
            "git_site_authors".into(),
            index.site_summary.clone().expect("site summary"),
        );
        let page_info = Self::info(&authors, blame, &index.site)?;
        let local_authors: Vec<_> = index
            .site_info
            .iter()
            .filter(|(email, _)| blame.authors.contains_key(email))
            .map(|(email, _)| &index.site.authors[email])
            .collect();
        let local_info = Self::info(&local_authors, blame, &index.site)?;
        let local_info: BTreeMap<_, _> = local_authors
            .iter()
            .map(|author| &author.email)
            .zip(local_info)
            .collect();
        let site_info = index
            .site_info
            .iter()
            .map(|(email, shared)| {
                local_info
                    .get(email)
                    .cloned()
                    .unwrap_or_else(|| shared.clone())
            })
            .collect();
        page.variables.insert(
            "git_info".into(),
            Dynamic::Map(BTreeMap::from([
                ("page_authors".into(), Dynamic::List(page_info)),
                ("site_authors".into(), Dynamic::List(site_info)),
            ])),
        );
        Ok(page)
    }

    fn sorted<'a>(&self, blame: &'a Blame, threshold: bool) -> Vec<&'a Author> {
        let mut authors = blame.authors.values().collect::<Vec<_>>();
        if self.settings.show_contribution
            || self.settings.show_line_count
            || self.settings.sort_authors_by == "contribution"
        {
            authors.sort_by(|left, right| {
                right
                    .lines
                    .cmp(&left.lines)
                    .then_with(|| left.name.cmp(&right.name))
            });
        } else {
            authors.sort_by(|left, right| left.name.cmp(&right.name));
        }
        if threshold
            && authors.len() > 1
            && self.settings.authorship_threshold_percent > 0
        {
            authors.retain(|author| {
                blame.total > 0
                    && u128::from(author.lines) * 100
                        > u128::from(blame.total)
                            * u128::from(
                                self.settings.authorship_threshold_percent,
                            )
            });
        }
        authors
    }

    fn name(&self, author: &Author) -> String {
        static FIELDS: OnceLock<Regex> = OnceLock::new();
        let name = encode_text(&author.name);
        if !self.settings.show_email_address {
            return name.into_owned();
        }
        let fields = FIELDS.get_or_init(|| {
            Regex::new(r"\{\{|\}\}|\{(email|name):?\}")
                .expect("href expression")
        });
        let href = fields.replace_all(
            &self.settings.href,
            |captures: &Captures<'_>| match &captures[0] {
                "{{" => "{",
                "}}" => "}",
                "{email}" | "{email:}" => &author.email,
                _ => &author.name,
            },
        );
        format!(
            "<a href=\"{}\">{name}</a>",
            encode_double_quoted_attribute(&href)
        )
    }

    fn page_summary(&self, authors: &[&Author], total: u64) -> String {
        let names = authors
            .iter()
            .map(|author| {
                let name = self.name(author);
                if self.settings.show_contribution && authors.len() > 1 {
                    format!("{name} ({})", percent(author.lines, total))
                } else {
                    name
                }
            })
            .collect::<Vec<_>>()
            .join(", ");
        format!("<span class=\"git-page-authors git-authors\">{names}</span>")
    }

    fn site_summary(&self, authors: &[&Author], total: u64) -> String {
        let mut result = String::from("<span class=\"git-authors\"><ul>");
        for author in authors {
            result.push_str("<li>");
            result.push_str(&self.name(author));
            if self.settings.show_line_count {
                let _ = write!(result, ": {} lines", author.lines);
            }
            if self.settings.show_contribution {
                let _ = write!(result, " ({})", percent(author.lines, total));
            }
            result.push_str("</li>");
        }
        result.push_str("</ul></span>");
        result
    }

    fn info(
        authors: &[&Author], page: &Blame, site: &Blame,
    ) -> Result<Vec<Dynamic>> {
        authors
            .iter()
            .map(|author| {
                let local = page.authors.get(&author.email);
                let lines = local.map_or(0, |author| author.lines);
                let last = local
                    .map(datetime)
                    .transpose()?
                    .map_or(Dynamic::Null, Dynamic::String);
                Ok(Dynamic::Map(BTreeMap::from([
                    ("name".into(), Dynamic::String(author.name.clone())),
                    ("email".into(), Dynamic::String(author.email.clone())),
                    ("last_datetime".into(), last),
                    ("lines".into(), Dynamic::Integer(i64::try_from(lines)?)),
                    (
                        "lines_all_pages".into(),
                        Dynamic::Integer(i64::try_from(
                            site.authors[&author.email].lines,
                        )?),
                    ),
                    (
                        "contribution".into(),
                        Dynamic::String(percent(lines, page.total)),
                    ),
                    (
                        "contribution_all_pages".into(),
                        Dynamic::String(percent(
                            site.authors[&author.email].lines,
                            site.total,
                        )),
                    ),
                ])))
            })
            .collect()
    }

    fn diagnostic(&self, message: &str) -> Result<()> {
        let level = if self.settings.strict {
            "WARNING"
        } else {
            "INFO"
        };
        eprintln!("{level} -  git-authors: {message}");
        if self.strict && self.settings.strict {
            bail!("git-authors: {message}");
        }
        Ok(())
    }
}

fn datetime(author: &Author) -> Result<String> {
    let offset = &author.timezone;
    anyhow::ensure!(
        offset.len() == 5 && offset.is_ascii(),
        "invalid Git author timezone"
    );
    let seconds =
        (offset[1..3].parse::<i32>()? * 60 + offset[3..5].parse::<i32>()?) * 60;
    let seconds = if offset.starts_with('-') {
        -seconds
    } else {
        seconds
    };
    let zone = jiff::tz::Offset::from_seconds(seconds)?.to_time_zone();
    let date = jiff::Timestamp::from_second(author.timestamp)?.to_zoned(zone);
    Ok(jiff::fmt::strtime::format(
        "%a %b %e %H:%M:%S %Y %z",
        &date,
    )?)
}

#[allow(clippy::cast_precision_loss)]
fn percent(lines: u64, total: u64) -> String {
    let value = if total == 0 {
        0.0
    } else {
        lines as f64 / total as f64 * 100.0
    };
    let mut value = format!("{value:.2}");
    if value.ends_with('0') {
        value.pop();
    }
    format!("{value}%")
}

/// Authorship HTML is inserted after Markdown, including inside code blocks.
pub fn replace(
    content: &str, variables: &BTreeMap<String, Dynamic>,
) -> Option<String> {
    static PLACEHOLDERS: OnceLock<Regex> = OnceLock::new();
    if !variables.contains_key("git_page_authors") {
        return None;
    }
    let placeholders = PLACEHOLDERS.get_or_init(|| {
        Regex::new(r"(?i)\{\{\s*(git_(?:page|site)_authors)\s*\}\}")
            .expect("authorship expression")
    });
    placeholders.is_match(content).then(|| {
        placeholders
            .replace_all(content, |captures: &Captures<'_>| {
                variables[&captures[1].to_ascii_lowercase()].to_string()
            })
            .into_owned()
    })
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeMap;
    use std::sync::Arc;
    use zrx::stream::function::Collection;
    use zrx::stream::{run, Change, Key};

    use super::{Blame, Index, SharedIndex};

    #[test]
    fn site_index_is_shared_across_page_products() {
        // A complete site index is broadcast to every page before rendering.
        let index = SharedIndex(Arc::new(Index {
            pages: BTreeMap::from([
                ("index.md".into(), Blame::default()),
                ("other.md".into(), Blame::default()),
            ]),
            ..Index::default()
        }));
        let shared = index.clone();
        let output = run::<u64, _>(|scope| {
            let pages = scope.iter([
                (1_u64, String::from("index.md")),
                (2_u64, String::from("other.md")),
            ]);
            let index =
                pages.reduce(move |_: &dyn Collection<Key<u64>, String>| {
                    Some(shared.clone())
                });
            pages.product(&index)
        })
        .unwrap()
        .collect::<Result<Vec<_>, _>>()
        .unwrap();

        // The same index must be retained for all pages, without deep copies.
        assert_eq!(output.len(), 2);
        for change in output {
            let Change::Insert(_, (source, shared)) = change else {
                panic!("expected a page with its site index");
            };

            assert!(shared.0.pages.contains_key(&source));
            assert!(Arc::ptr_eq(&index.0, &shared.0));
        }
    }
}
