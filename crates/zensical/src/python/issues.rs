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

// ----------------------------------------------------------------------------

//! Issues.

use ahash::{HashMap, HashSet};
use ariadne::{Color, Config, IndexType, Label, Report, ReportKind, Source};
use percent_encoding::percent_decode_str;
use std::ops::Range;
use std::path::{Component, Path, PathBuf};
use std::slice::Iter;

use zrx::id::Id;
use zrx::stream::Key;

use crate::compat::mkdocs::plugin::autorefs::UnresolvedAutorefs;
use crate::config::validation::Validation;
use crate::path::SourcePath;

use super::collector::reference::{
    LinkKind, LinkReference, LinkReferenceKind, Reference,
};
use super::collector::{Anchors, SharedReferences};
use super::span::Span;

mod error;

pub use error::{Error, Result};

// ----------------------------------------------------------------------------
// Enums
// ----------------------------------------------------------------------------

/// Issue.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Issue {
    /// Autoref with no matching identifier.
    ///
    /// The span is optional, since autorefs might be introduced by templates
    /// or transformations, in which case they cannot be located in the source.
    UnresolvedAutoref {
        path: SourcePath,
        span: Option<Span>,
        id: String,
    },
    /// Link or image reference with no matching definition.
    UnresolvedReference {
        path: SourcePath,
        span: Span,
        id: String,
    },
    /// Footnote reference with no matching definition.
    UnresolvedFootnote {
        path: SourcePath,
        span: Span,
        id: String,
    },
    /// Link definition that is never referenced.
    UnusedDefinition {
        path: SourcePath,
        span: Span,
        id: String,
    },
    /// Footnote definition that is never referenced.
    UnusedFootnote {
        path: SourcePath,
        span: Span,
        id: String,
    },
    /// Shadowed link definition.
    ShadowedDefinition {
        path: SourcePath,
        span: Span,
        id: String,
    },
    /// Shadowed footnote definition.
    ShadowedFootnote {
        path: SourcePath,
        span: Span,
        id: String,
    },
    /// Invalid link.
    InvalidLink {
        path: SourcePath,
        span: Span,
        href: String,
    },
    /// Invalid link anchor
    InvalidLinkAnchor {
        path: SourcePath,
        span: Span,
        href: String,
        anchor: String,
    },
    /// Image that does not resolve to a file in the documentation.
    InvalidImage {
        path: SourcePath,
        span: Span,
        href: String,
    },
}

// ----------------------------------------------------------------------------
// Structs
// ----------------------------------------------------------------------------

/// Issues.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Issues<'a> {
    /// Markdown contents for printing errors.
    contents: HashMap<SourcePath, &'a str>,
    /// Inner set of issues.
    inner: Vec<Issue>,
}

// ----------------------------------------------------------------------------

impl Issue {
    /// Returns the path of the issue.
    pub fn path(&self) -> &SourcePath {
        match self {
            Issue::UnresolvedAutoref { path, .. }
            | Issue::UnresolvedReference { path, .. }
            | Issue::UnresolvedFootnote { path, .. }
            | Issue::UnusedDefinition { path, .. }
            | Issue::UnusedFootnote { path, .. }
            | Issue::ShadowedDefinition { path, .. }
            | Issue::ShadowedFootnote { path, .. }
            | Issue::InvalidLink { path, .. }
            | Issue::InvalidLinkAnchor { path, .. }
            | Issue::InvalidImage { path, .. } => path,
        }
    }

    /// Returns the span of the issue, if it can be located in the source.
    pub fn span(&self) -> Option<&Span> {
        match self {
            Issue::UnresolvedAutoref { span, .. } => span.as_ref(),
            Issue::UnresolvedReference { span, .. }
            | Issue::UnresolvedFootnote { span, .. }
            | Issue::UnusedDefinition { span, .. }
            | Issue::UnusedFootnote { span, .. }
            | Issue::ShadowedDefinition { span, .. }
            | Issue::ShadowedFootnote { span, .. }
            | Issue::InvalidLink { span, .. }
            | Issue::InvalidLinkAnchor { span, .. }
            | Issue::InvalidImage { span, .. } => Some(span),
        }
    }
}

// ----------------------------------------------------------------------------
// Implementations
// ----------------------------------------------------------------------------

impl<'a> Issues<'a> {
    /// Create a new set of issues.
    ///
    /// The settled validation relation outlives construction and printing, so
    /// source text, anchors and unresolved autorefs remain borrowed. This
    /// iterator boundary must not materialize owned values: doing so would
    /// duplicate the largest validation payloads at peak.
    ///
    /// Images may reference any file in the documentation, not only pages, so
    /// the relative paths of all sources are required to validate them.
    #[allow(clippy::too_many_lines)]
    pub fn new<T>(
        iter: T, sources: &[String], absolute_links_relative_to_docs: bool,
    ) -> Self
    where
        T: IntoIterator<
            Item = (
                &'a Key<Id>,
                &'a (SharedReferences, Anchors, UnresolvedAutorefs),
            ),
        >,
    {
        let mut issues = Vec::new();
        let mut contents = HashMap::default();

        // Create link map and anchor map and find inner-page issues
        let mut link_map = HashMap::default();
        let mut anchor_map = HashMap::default();
        for (key, (references, anchors, autorefs)) in iter {
            let id = key.try_as_id().expect("invariant");
            let path = id
                .location()
                .parse::<SourcePath>()
                .expect("provider identity must be a canonical source path");

            // Associate anchors with their location for lookup
            contents.insert(path.clone(), references.markdown());
            anchor_map.insert(
                path.as_str().to_string(),
                anchors
                    .into_iter()
                    .map(String::as_str)
                    .collect::<HashSet<_>>(),
            );

            // Collect all links for each page for cross-page checking later.
            // Definitions used by an image are validated like inline images.
            // Shared definitions are also checked as ordinary page links.
            let mut image_defs = HashSet::default();
            let mut link_defs_used = HashSet::default();
            for reference in references.iter() {
                if let Reference::LinkReference(link) = reference {
                    let markdown = references.markdown();
                    let id = to_id(&markdown[link.id.start..link.id.end]);
                    match link.kind {
                        LinkReferenceKind::Image => {
                            image_defs.insert(id);
                        }
                        LinkReferenceKind::Link => {
                            link_defs_used.insert(id);
                        }
                    }
                }
            }
            let mut mappings = Vec::new();
            #[allow(clippy::case_sensitive_file_extension_comparisons)]
            for reference in references.iter() {
                if let Reference::Link(link) = reference {
                    let href =
                        &references.markdown()[link.href.start..link.href.end];
                    if !href.starts_with("http://")
                        && !href.starts_with("https://")
                    {
                        mappings.push((
                            link.href,
                            href,
                            link.kind == LinkKind::Image,
                        ));
                    }
                }
                if let Reference::LinkDefinition(link) = reference {
                    let href =
                        &references.markdown()[link.href.start..link.href.end];
                    if !href.starts_with("http://")
                        && !href.starts_with("https://")
                    {
                        let id = to_id(
                            &references.markdown()[link.id.start..link.id.end],
                        );
                        if image_defs.contains(&id) {
                            mappings.push((link.href, href, true));
                        }
                        if !image_defs.contains(&id)
                            || link_defs_used.contains(&id)
                        {
                            mappings.push((link.href, href, false));
                        }
                    }
                }
            }
            link_map.insert(path.clone(), mappings);

            // Initialize link and footnote definitions
            let mut link_defs = HashMap::default();
            let mut note_defs = HashMap::default();

            // 1st pass - collect link and footnote definitions
            let markdown = references.markdown();
            for reference in references.iter() {
                match reference {
                    Reference::LinkDefinition(link) => {
                        let id = &markdown[link.id.start..link.id.end];
                        if let Some(prev) = link_defs.insert(to_id(id), link) {
                            issues.push(Issue::ShadowedDefinition {
                                path: path.clone(),
                                span: (prev.id.start..prev.id.end).into(),
                                id: id.to_string(),
                            });
                        }
                    }
                    Reference::FootnoteDefinition(note) => {
                        let id = &markdown[note.id.start..note.id.end];
                        if let Some(prev) = note_defs.insert(to_id(id), note) {
                            issues.push(Issue::ShadowedFootnote {
                                path: path.clone(),
                                span: (prev.id.start..prev.id.end).into(),
                                id: id.to_string(),
                            });
                        }
                    }
                    _ => {}
                }
            }

            // Initialize used link and footnote definitions
            let mut used_link_defs = HashSet::default();
            let mut used_note_defs = HashSet::default();

            // 2nd pass - check link and footnote references
            for reference in references.iter() {
                match reference {
                    Reference::LinkReference(link) => {
                        let id = &markdown[link.id.start..link.id.end];
                        if link_defs.contains_key(&to_id(id)) {
                            used_link_defs.insert(to_id(id));
                        } else {
                            issues.push(Issue::UnresolvedReference {
                                path: path.clone(),
                                span: (link.id.start..link.id.end).into(),
                                id: id.to_string(),
                            });
                        }
                    }
                    Reference::FootnoteReference(note) => {
                        let id = &markdown[note.id.start..note.id.end];
                        if note_defs.contains_key(&to_id(id)) {
                            used_note_defs.insert(to_id(id));
                        } else {
                            issues.push(Issue::UnresolvedFootnote {
                                path: path.clone(),
                                span: (note.id.start..note.id.end).into(),
                                id: id.to_string(),
                            });
                        }
                    }
                    _ => {}
                }
            }

            // Collect all remaining link definitions as unused
            for link in link_defs.into_values() {
                let id = &markdown[link.id.start..link.id.end];
                if !used_link_defs.contains(&to_id(id)) {
                    issues.push(Issue::UnusedDefinition {
                        path: path.clone(),
                        span: (link.id.start..link.id.end).into(),
                        id: id.to_string(),
                    });
                }
            }

            // Collect all remaining footnote definitions as unused
            for note in note_defs.into_values() {
                let id = &markdown[note.id.start..note.id.end];
                if !used_note_defs.contains(&to_id(id)) {
                    issues.push(Issue::UnusedFootnote {
                        path: path.clone(),
                        span: (note.id.start..note.id.end).into(),
                        id: id.to_string(),
                    });
                }
            }

            // Report autorefs that failed to resolve while rendering the
            // page. Index the identifiers autorefs derives from the source
            // link references, so issues point at the exact location. When
            // an identifier cannot be located, e.g. because the autoref was
            // introduced by a template, fall back to a page-level issue.
            let mut spans = HashMap::<_, Vec<Span>>::default();
            for reference in references.iter() {
                if let Reference::LinkReference(link) = reference
                    && let Some(id) = autoref_id(markdown, link)
                {
                    spans
                        .entry(id)
                        .or_default()
                        .push((link.id.start..link.id.end).into());
                }
            }
            for id in autorefs.iter() {
                if let Some(spans) = spans.get(id.as_str()) {
                    for span in spans {
                        issues.push(Issue::UnresolvedAutoref {
                            path: path.clone(),
                            span: Some(*span),
                            id: id.clone(),
                        });
                    }
                } else {
                    issues.push(Issue::UnresolvedAutoref {
                        path: path.clone(),
                        span: None,
                        id: id.clone(),
                    });
                }
            }
        }

        // Index the source paths once, so that images can be looked up
        let sources: HashSet<&str> =
            sources.iter().map(String::as_str).collect();

        // Check links across pages for issues
        for (base, mappings) in link_map {
            let base_path = Path::new(base.as_str());
            for (span, href, image) in mappings {
                // Network-path references are external URLs. Rooted paths are
                // resolved from docs_dir only when the MkDocs setting is enabled.
                if href.starts_with("//") {
                    continue;
                }
                if image {
                    if is_external_href(href) {
                        continue;
                    }
                    let path =
                        href.split_once('?').map_or(href, |(path, _)| path);
                    let path =
                        path.split_once('#').map_or(path, |(path, _)| path);
                    let path = decode_markdown_href(path);
                    if path.is_empty() {
                        continue;
                    }
                    let link = resolve_image(base_path, &path);
                    if !sources.contains(link.as_str()) {
                        issues.push(Issue::InvalidImage {
                            path: base.clone(),
                            span,
                            href: link,
                        });
                    }
                    continue;
                }
                if let Some((path, anchor)) = href.split_once('#') {
                    let offset = path.len();
                    let path =
                        path.split_once('?').map_or(path, |(path, _)| path);
                    let path = decode_markdown_href(path);
                    let anchor = decode_markdown_href(anchor);
                    let (anchor, len) =
                        if let Some((left, right)) = anchor.split_once(":~:") {
                            (left.to_string(), right.len() + 3)
                        } else {
                            (anchor, 0)
                        };

                    // Skip empty anchors since they are technically valid
                    if anchor.is_empty() {
                        continue;
                    }

                    // We must check if the path looks like a Markdown file
                    // used as a directory before checking if it looks like a
                    // Markdown file at all, since the former is invalid which
                    // we need to report as an invalid link
                    if !path.is_empty() && !is_markdown_path(&path) {
                        if is_invalid_markdown_path(&path) {
                            issues.push(Issue::InvalidLink {
                                path: base.clone(),
                                span,
                                href: resolve_link(
                                    base_path,
                                    &path,
                                    absolute_links_relative_to_docs,
                                ),
                            });
                        }
                        continue;
                    }

                    // Resolve the link against the base path
                    let link = resolve_link(
                        base_path,
                        &path,
                        absolute_links_relative_to_docs,
                    );

                    // Check if the link exists, and if it does, whether the
                    // anchor exists on the target page
                    if let Some(anchors) = anchor_map.get(&link) {
                        if !anchors.contains(anchor.as_str()) {
                            issues.push(Issue::InvalidLinkAnchor {
                                path: base.clone(),
                                span: Span::from(
                                    (span.start + offset + 1)..span.end - len,
                                ),
                                href: href.to_string(),
                                anchor: anchor.clone(),
                            });
                        }
                    } else {
                        issues.push(Issue::InvalidLink {
                            path: base.clone(),
                            span,
                            href: link,
                        });
                    }
                } else {
                    let href =
                        href.split_once('?').map_or(href, |(path, _)| path);
                    let href = decode_markdown_href(href);
                    if !is_markdown_path(&href) {
                        if is_invalid_markdown_path(&href) {
                            issues.push(Issue::InvalidLink {
                                path: base.clone(),
                                span,
                                href: resolve_link(
                                    base_path,
                                    &href,
                                    absolute_links_relative_to_docs,
                                ),
                            });
                        }
                        continue;
                    }

                    let link = resolve_link(
                        base_path,
                        &href,
                        absolute_links_relative_to_docs,
                    );

                    if !anchor_map.contains_key(&link) {
                        issues.push(Issue::InvalidLink {
                            path: base.clone(),
                            span,
                            href: link,
                        });
                    }
                }
            }
        }

        // Sort issues by path, then by span
        issues.sort_by(|a, b| {
            a.path().cmp(b.path()).then_with(|| {
                let a = a.span().map_or(0, |span| span.start);
                let b = b.span().map_or(0, |span| span.start);
                a.cmp(&b)
            })
        });

        // Return issues
        Self { contents, inner: issues }
    }

    /// Prints the issue to stderr.
    #[allow(clippy::match_same_arms)]
    #[allow(clippy::too_many_lines)]
    pub fn print(&self, validation: &Validation, strict: bool) -> Result {
        let mut count = 0;
        for issue in &self.inner {
            // Determine the path and kind of report
            let path = issue.path().as_str();
            let kind = match issue {
                Issue::UnresolvedAutoref { .. } => {
                    if !validation.invalid_links {
                        continue;
                    }
                    ReportKind::Warning
                }
                Issue::UnresolvedReference { .. } => {
                    if !validation.unresolved_references {
                        continue;
                    }
                    ReportKind::Warning
                }
                Issue::UnresolvedFootnote { .. } => {
                    if !validation.unresolved_footnotes {
                        continue;
                    }
                    ReportKind::Warning
                }
                Issue::UnusedDefinition { .. } => {
                    if !validation.unused_definitions {
                        continue;
                    }
                    ReportKind::Warning
                }
                Issue::UnusedFootnote { .. } => {
                    if !validation.unused_footnotes {
                        continue;
                    }
                    ReportKind::Warning
                }
                Issue::ShadowedDefinition { .. } => {
                    if !validation.shadowed_definitions {
                        continue;
                    }
                    ReportKind::Warning
                }
                Issue::ShadowedFootnote { .. } => {
                    if !validation.shadowed_footnotes {
                        continue;
                    }
                    ReportKind::Warning
                }
                Issue::InvalidLink { .. } => {
                    if !validation.invalid_links {
                        continue;
                    }
                    ReportKind::Warning
                }
                Issue::InvalidLinkAnchor { .. } => {
                    if !validation.invalid_link_anchors {
                        continue;
                    }
                    ReportKind::Warning
                }
                Issue::InvalidImage { .. } => {
                    if !validation.invalid_links {
                        continue;
                    }
                    ReportKind::Warning
                }
            };

            // Determine the label message and color
            let (message, color) = match issue {
                Issue::UnresolvedAutoref { .. } => {
                    ("unresolved autoref", Color::Yellow)
                }
                Issue::UnresolvedReference { .. } => {
                    ("unresolved link reference", Color::Yellow)
                }
                Issue::UnresolvedFootnote { .. } => {
                    ("unresolved footnote reference", Color::Yellow)
                }
                Issue::UnusedDefinition { .. } => {
                    ("unused link definition", Color::Yellow)
                }
                Issue::UnusedFootnote { .. } => {
                    ("unused footnote definition", Color::Yellow)
                }
                Issue::ShadowedDefinition { .. } => {
                    ("shadowed link definition", Color::Yellow)
                }
                Issue::ShadowedFootnote { .. } => {
                    ("shadowed footnote definition", Color::Yellow)
                }
                Issue::InvalidLink { .. } => {
                    ("page does not exist", Color::Yellow)
                }
                Issue::InvalidLinkAnchor { .. } => {
                    ("anchor does not exist", Color::Yellow)
                }
                Issue::InvalidImage { .. } => {
                    ("image does not exist", Color::Yellow)
                }
            };

            // Issues without a span cannot be located in the source, so we
            // print a plain report that only mentions the page they occur on
            let Some(span) = issue.span() else {
                let Issue::UnresolvedAutoref { id, .. } = issue else {
                    unreachable!("only autorefs may lack spans");
                };
                Report::build(kind, (path, 0..0))
                    .with_message(format!("{message} `{id}` in {path}"))
                    .finish()
                    .eprint((path, Source::from("")))?;
                count += 1;
                continue;
            };

            // Create report
            let builder = Report::build(kind, (path, Range::from(*span)))
                .with_message(message)
                .with_label(
                    Label::new((path, Range::from(*span)))
                        .with_message(message)
                        .with_color(color),
                );

            // Obtain Markdown source
            let source =
                self.contents.get(issue.path()).copied().unwrap_or_default();

            // Create and print report
            builder
                .with_config(Config::default().with_index_type(IndexType::Byte))
                .finish()
                .eprint((path, Source::from(source)))?;
            count += 1;
        }

        // Print summary, if any issues were found
        if count > 0 {
            let s = if count == 1 { "" } else { "s" };
            eprintln!("{count} issue{s} found");
            if strict {
                return Err(Error::Strict);
            }
        } else {
            eprintln!("No issues found");
        }
        Ok(())
    }

    /// Returns the number of issues.
    pub fn len(&self) -> usize {
        self.inner.len()
    }

    /// Returns whether there are no issues.
    pub fn is_empty(&self) -> bool {
        self.inner.is_empty()
    }
}

// ----------------------------------------------------------------------------
// Trait implementations
// ----------------------------------------------------------------------------

impl<'b> IntoIterator for &'b Issues<'_> {
    type Item = &'b Issue;
    type IntoIter = Iter<'b, Issue>;

    /// Creates an iterator over the issues.
    #[inline]
    fn into_iter(self) -> Self::IntoIter {
        self.inner.iter()
    }
}

// ----------------------------------------------------------------------------
// Functions
// ----------------------------------------------------------------------------

/// Returns the identifier passed to autorefs for a link reference.
fn autoref_id<'a>(markdown: &'a str, link: &LinkReference) -> Option<&'a str> {
    if link.kind != LinkReferenceKind::Link {
        return None;
    }

    let id = &markdown[link.id.start..link.id.end];
    if link.id != link.text {
        return Some(id);
    }

    // Autorefs only processes collapsed references (`[text][]`), not
    // shortcut references (`[text]`). For an implicit identifier consisting
    // of one code span, it uses the code content as the exact identifier.
    if markdown.get(link.text.end..link.end) != Some("][]") {
        return None;
    }
    Some(code_span_contents(id).unwrap_or(id))
}

/// Returns the contents when a value consists of exactly one code span.
fn code_span_contents(value: &str) -> Option<&str> {
    let delimiter_len = value.bytes().take_while(|byte| *byte == b'`').count();
    if delimiter_len == 0 || value.len() <= delimiter_len * 2 {
        return None;
    }

    let trailing_len =
        value.bytes().rev().take_while(|byte| *byte == b'`').count();
    if trailing_len != delimiter_len {
        return None;
    }

    let contents = &value[delimiter_len..value.len() - delimiter_len];
    let mut bytes = contents.bytes().peekable();
    while let Some(byte) = bytes.next() {
        if byte != b'`' {
            continue;
        }

        let mut run_len = 1;
        while bytes.next_if_eq(&b'`').is_some() {
            run_len += 1;
        }
        if run_len == delimiter_len {
            return None;
        }
    }

    Some(contents.trim())
}

/// Converts an id to a normalized form for comparison.
fn to_id(id: &str) -> String {
    let iter = id.split_whitespace();
    iter.collect::<Vec<_>>().join(" ").to_lowercase()
}

/// Normalizes a path by removing `.` and resolving `..`.
fn normalize(path: PathBuf) -> PathBuf {
    let mut components = Vec::new();
    for component in path.components() {
        match component {
            Component::ParentDir => {
                components.pop();
            }
            Component::CurDir => {}
            c => components.push(c),
        }
    }
    components.iter().collect()
}

/// Resolves a relative URL against a base path.
fn resolve_relative<P>(base: P, href: &str) -> PathBuf
where
    P: AsRef<Path>,
{
    if href.is_empty() {
        return base.as_ref().to_path_buf();
    }
    let base_dir = base.as_ref().parent().unwrap_or(Path::new(""));
    normalize(base_dir.join(href))
}

/// Resolves a UTF-8 authored URL path into its normalized lookup form.
fn resolve_link(
    base: &Path, href: &str, absolute_links_relative_to_docs: bool,
) -> String {
    let path = if absolute_links_relative_to_docs && href.starts_with('/') {
        normalize(PathBuf::from(&href[1..]))
    } else {
        resolve_relative(base, href)
    };
    let path = path
        .to_str()
        .expect("a path constructed from UTF-8 link text remains UTF-8");
    to_slash(path)
}

/// Resolves an image destination to a path inside the documentation.
///
/// Rooted destinations always point to the root of the documentation, because
/// the documentation directory is published as the root of the site. They are
/// therefore independent of the setting for rooted page links, which can also
/// refer to the root of the site.
fn resolve_image(base: &Path, href: &str) -> String {
    let path = match href.strip_prefix('/') {
        Some(href) => normalize(PathBuf::from(href)),
        None => resolve_relative(base, href),
    };
    let path = path
        .to_str()
        .expect("a path constructed from UTF-8 link text remains UTF-8");
    to_slash(path)
}

/// Returns whether a link destination leaves the documentation.
///
/// Network-path references and absolute URLs point outside of the sources, so
/// they are never resolved against the documentation directory.
fn is_external_href(href: &str) -> bool {
    if href.starts_with("//") {
        return true;
    }
    let Some((scheme, _)) = href.split_once(':') else {
        return false;
    };
    let mut chars = scheme.chars();
    chars.next().is_some_and(|char| char.is_ascii_alphabetic())
        && chars.all(|char| {
            char.is_ascii_alphanumeric() || matches!(char, '+' | '-' | '.')
        })
}

/// Returns whether a URL path points directly to a Markdown file.
fn is_markdown_path(path: &str) -> bool {
    // Trailing slashes are accepted for MkDocs compatibility.
    let path = path.trim_end_matches('/');
    path.rsplit('/').next().is_some_and(|name| {
        name.rsplit_once('.')
            .is_some_and(|(_, ext)| ext.eq_ignore_ascii_case("md"))
    })
}

/// Returns whether a URL path looks like a Markdown file used as a directory.
fn is_invalid_markdown_path(path: &str) -> bool {
    path.split('/').any(|name| {
        name.rsplit_once('.')
            .is_some_and(|(_, ext)| ext.eq_ignore_ascii_case("md"))
    })
}

/// Decodes a percent-encoded URL.
fn decode_href(href: &str) -> String {
    percent_decode_str(href).decode_utf8_lossy().into_owned()
}

/// Decodes a Markdown link destination.
fn decode_markdown_href(href: &str) -> String {
    unescape_markdown(&decode_href(href))
}

/// Unescapes Markdown punctuation escapes.
fn unescape_markdown(value: &str) -> String {
    let mut result = String::with_capacity(value.len());
    let mut chars = value.chars().peekable();
    while let Some(char) = chars.next() {
        if char == '\\'
            && chars
                .peek()
                .is_some_and(|char| is_markdown_escapable(*char))
        {
            result.push(chars.next().expect("checked above"));
        } else {
            result.push(char);
        }
    }
    result
}

/// Returns whether a character can be escaped in Markdown.
fn is_markdown_escapable(char: char) -> bool {
    matches!(
        char,
        '\\' | '`'
            | '*'
            | '_'
            | '{'
            | '}'
            | '['
            | ']'
            | '>'
            | '('
            | ')'
            | '#'
            | '+'
            | '-'
            | '.'
            | '!'
    )
}

/// Converts a path string to use forward slashes for consistent cross-platform
/// map key comparisons, since markdown hrefs always use forward slashes.
fn to_slash(path: &str) -> String {
    path.replace('\\', "/")
}

// ----------------------------------------------------------------------------
// Tests
// ----------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::{
        autoref_id, code_span_contents, decode_markdown_href, is_external_href,
        is_invalid_markdown_path, is_markdown_path, resolve_image,
    };
    use crate::python::collector::reference::{
        LinkReference, LinkReferenceKind,
    };

    #[test]
    fn implicit_code_span_is_unwrapped_for_autorefs() {
        let markdown = "[`warnings.deprecated`][]";
        let id_end = markdown.len() - 3;
        let link = LinkReference {
            start: 0,
            end: markdown.len(),
            kind: LinkReferenceKind::Link,
            text: (1..id_end).into(),
            id: (1..id_end).into(),
        };

        assert_eq!(autoref_id(markdown, &link), Some("warnings.deprecated"));
    }

    #[test]
    fn only_implicit_code_spans_are_unwrapped_for_autorefs() {
        let shortcut = "[`identifier`]";
        let id_end = shortcut.len() - 1;
        let shortcut_link = LinkReference {
            start: 0,
            end: shortcut.len(),
            kind: LinkReferenceKind::Link,
            text: (1..id_end).into(),
            id: (1..id_end).into(),
        };
        assert_eq!(autoref_id(shortcut, &shortcut_link), None);

        let explicit = "[label][`identifier`]";
        let explicit_link = LinkReference {
            start: 0,
            end: explicit.len(),
            kind: LinkReferenceKind::Link,
            text: (1..6).into(),
            id: (8..explicit.len() - 1).into(),
        };
        assert_eq!(autoref_id(explicit, &explicit_link), Some("`identifier`"));
    }

    #[test]
    fn code_span_delimiters_must_match() {
        assert_eq!(
            code_span_contents("``identifier`value``"),
            Some("identifier`value")
        );
        assert_eq!(code_span_contents("` identifier `"), Some("identifier"));
        assert_eq!(code_span_contents("`identifier``"), None);
        assert_eq!(code_span_contents("`one` and `two`"), None);
    }

    #[test]
    fn markdown_path_must_end_in_md_file() {
        assert!(is_markdown_path("target.md"));
        assert!(is_markdown_path("docs/target.md"));
        assert!(is_markdown_path("docs/target.MD"));

        assert!(!is_markdown_path(""));
        assert!(!is_markdown_path("target/"));
        assert!(!is_markdown_path("/"));

        // Markdown file URLs are accepted with trailing slashes.
        assert!(is_markdown_path("target.md/"));
        assert!(is_markdown_path("docs/target.md/"));
        assert!(is_markdown_path("docs/target.MD/"));
        assert!(is_markdown_path("target.md/index.md/"));

        // A child path after a Markdown file is still rejected.
        assert!(!is_markdown_path("target.md/child"));
    }

    #[test]
    fn markdown_path_as_directory_is_invalid() {
        assert!(is_invalid_markdown_path("target.md/child"));
        assert!(is_invalid_markdown_path("docs/target.md/child"));
        assert!(is_invalid_markdown_path("docs/target.MD/child"));

        assert!(!is_invalid_markdown_path(""));
        assert!(!is_invalid_markdown_path("target/"));
        assert!(!is_invalid_markdown_path("target.mdx/"));
    }

    #[test]
    fn external_hrefs_are_not_resolved_against_the_documentation() {
        // Absolute URLs and network-path references point outside of docs.
        assert!(is_external_href("https://example.com/image.png"));
        assert!(is_external_href("http://example.com/image.png"));
        assert!(is_external_href("data:image/png;base64,AAAA"));
        assert!(is_external_href("mailto:user@example.com"));
        assert!(is_external_href("//cdn.example.com/image.png"));

        // Relative and rooted paths are resolved against the documentation.
        assert!(!is_external_href("assets/image.png"));
        assert!(!is_external_href("../image.png"));
        assert!(!is_external_href("/assets/image.png"));
        assert!(!is_external_href("image.png?v=1"));
    }

    #[test]
    fn images_resolve_rooted_paths_from_the_documentation() {
        let base = std::path::Path::new("guide/page.md");

        // Relative paths are resolved against the containing page.
        assert_eq!(resolve_image(base, "../assets/a.png"), "assets/a.png");
        assert_eq!(resolve_image(base, "a.png"), "guide/a.png");

        // Rooted paths always start at the root of the documentation.
        assert_eq!(resolve_image(base, "/assets/a.png"), "assets/a.png");
    }

    #[test]
    fn markdown_href_decodes_escapes() {
        assert_eq!(decode_markdown_href("#a\\_b"), "#a_b");
        assert_eq!(decode_markdown_href(r"a\%b"), r"a\%b");
        assert_eq!(decode_markdown_href(r"a\:b"), r"a\:b");
        assert_eq!(decode_markdown_href(r"a\qb"), r"a\qb");
    }
}
