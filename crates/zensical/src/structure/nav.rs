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

//! Navigation.

use ahash::{HashMap, HashSet};
use pyo3::types::{PyAny, PyAnyMethods};
use pyo3::{Bound, FromPyObject, PyResult};
use serde::Serialize;
use std::hash::{DefaultHasher, Hash, Hasher};
use std::path::Path;
use std::sync::Arc;

use zrx::scheduler::Value;

use crate::path::SourcePath;

use super::page::Page;

mod item;
mod iter;
mod plan;
mod view;

pub use item::NavigationItem;
use iter::Iter;
pub use plan::{Plan, PlanItem};
pub use view::NavigationView;

// ----------------------------------------------------------------------------
// Structs
// ----------------------------------------------------------------------------

/// Navigation.
///
/// Besides the list of navigation items, this also provides methods to create
/// a navigation from a list of pages, and to set the active item based on the
/// current page, as well as to retrieve ancestors, previous and next pages.
/// This mirrors MkDocs' behavior, which is important for compatibility.
#[derive(Clone, Debug, PartialEq, Eq, FromPyObject, Serialize)]
pub struct Navigation {
    /// Navigation items.
    #[pyo3(from_py_with = extract_shared_items)]
    pub items: Arc<Vec<NavigationItem>>,
    /// Homepage, if defined.
    pub homepage: Option<NavigationItem>,
    /// Precomputed navigation-structure hash.
    pub hash: u64,
    /// Site snapshot generation this navigation was created from.
    #[serde(skip)]
    pub generation: u64,
    /// Hidden items are retained for isolated section traversal.
    #[pyo3(default, from_py_with = extract_shared_items)]
    #[serde(skip)]
    pub(crate) omitted: Arc<Vec<NavigationItem>>,
    /// Whether hidden pages are included in the template-facing page list.
    #[pyo3(default)]
    #[serde(skip)]
    pub(crate) headless_included: bool,
    /// Navigation ancestry before entries are hidden or removed.
    #[pyo3(default, from_py_with = extract_shared_items)]
    #[serde(skip)]
    pub(crate) ancestry: Arc<Vec<NavigationItem>>,
    /// Whether previous and next connections are limited to resolved pages.
    #[pyo3(default)]
    #[serde(skip)]
    pub(crate) page_only_connections: bool,
}

// ----------------------------------------------------------------------------

/// Navigation together with page facts established while resolving it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct NavigationResolution {
    /// Template-facing navigation.
    pub navigation: Navigation,
    /// Explicit titles from the first navigation occurrence of each page.
    title_overrides: Arc<HashMap<SourcePath, String>>,
}

/// Immutable items attached beside one resolved index page.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct NavigationContribution {
    /// URL of the index page that owns the contributed items.
    pub index_url: String,
    /// Whether a root index can receive sibling items.
    pub allow_root: bool,
    /// Ordered items appended after the index page.
    pub items: Vec<NavigationItem>,
}

// ----------------------------------------------------------------------------
// Implementations
// ----------------------------------------------------------------------------

impl Navigation {
    /// The title from the first configured source reference is returned.
    pub(crate) fn configured_title<'a>(
        items: &'a [NavigationItem], source: &SourcePath,
    ) -> Option<&'a str> {
        Iter::new(items)
            .find(|item| {
                item.url.as_deref().and_then(navigation_source).as_ref()
                    == Some(source)
            })
            .and_then(|item| item.title.as_deref())
    }

    /// Creates a navigation from the given items.
    pub fn new(items: Vec<NavigationItem>, pages: Vec<Page>) -> Self {
        Self::resolve(items, pages).navigation
    }

    /// Resolves navigation and retains page facts needed by the workflow.
    pub fn resolve(
        items: Vec<NavigationItem>, pages: Vec<Page>,
    ) -> NavigationResolution {
        if items.is_empty() {
            return NavigationResolution {
                navigation: Self::from(pages),
                title_overrides: Arc::default(),
            };
        }
        Self::from_plan(items, pages)
    }

    /// Creates navigation from an explicit plan, including an empty one.
    fn from_plan(
        mut items: Vec<NavigationItem>, pages: Vec<Page>,
    ) -> NavigationResolution {
        // Create a map of pages for easy lookup, so we can resolve titles and
        // icons from the file location of the respective page.
        let pages = pages
            .into_iter()
            .map(|page| (page.source().to_string(), page))
            .collect::<HashMap<_, _>>();

        // Since a navigation structure is given, attach page facts and retain
        // the explicit title from the first occurrence of each resolved page.
        let mut seen = HashSet::default();
        let mut title_overrides = HashMap::default();
        resolve_items(&mut items, &pages, &mut seen, &mut title_overrides);

        // A homepage must be a root index source, not merely an index page at
        // the top navigation level. This mirrors MkDocs' URL constraint and
        // prevents nested index pages and external links from becoming home.
        let home = [
            "index.md",
            "index.ipynb",
            "index.py",
            "README.md",
            "README.ipynb",
            "README.py",
        ]
        .iter()
        .find_map(|source| pages.get(*source));
        let mut homepage = home.and_then(|page| {
            items
                .iter()
                .find(|item| item.url.as_deref() == Some(&page.url))
                .cloned()
        });
        if homepage.is_none()
            && let Some(page) = home
            && !Iter::new(&items)
                .any(|item| item.url.as_deref() == Some(&page.url))
        {
            homepage = Some(NavigationItem {
                title: Some(page.title.clone()),
                url: Some(page.url.clone()),
                canonical_url: page.canonical_url.clone(),
                meta: Some(page.meta.clone()),
                children: Vec::new(),
                is_index: true,
                active: false,
            });
        }

        // Precompute hash
        let hash = navigation_hash(&items);

        // Return navigation
        NavigationResolution {
            navigation: Self {
                items: Arc::new(items),
                homepage,
                hash,
                generation: 0,
                omitted: Arc::default(),
                headless_included: false,
                ancestry: Arc::default(),
                page_only_connections: false,
            },
            title_overrides: Arc::new(title_overrides),
        }
    }

    /// Returns ancestors of the page with the given URL.
    ///
    /// Note that only the ancestors, not the page itself is returned, which
    /// again, mirrors MkDocs' behavior, and is necessary for breadcrumbs.
    pub fn ancestors(&self, page: &Page) -> Vec<NavigationItem> {
        self.ancestors_for_url(&page.url)
    }

    /// Returns ancestors of a page URL without requiring the complete page.
    pub fn ancestors_for_url(&self, url: &str) -> Vec<NavigationItem> {
        // Recursively find ancestors of the page with the given URL.
        fn recurse<'a>(
            items: &'a [NavigationItem], url: &str,
            ancestors: &mut Vec<&'a NavigationItem>,
        ) -> bool {
            for item in items {
                // If this item's URL matches, we've found the page.
                if item.url.as_deref() == Some(url) {
                    return true;
                }

                // Recurse into children, then treat this item as a potential
                // ancestor, and push it before recursing and pop if the branch
                // does not contain the page.
                if !item.children.is_empty() {
                    ancestors.push(item);
                    if recurse(&item.children, url, ancestors) {
                        return true;
                    }
                    ancestors.pop();
                }
            }
            false
        }

        // Clone the ancestors into owned items and reverse them, so we start
        // at the ancestor closest to the page, not the root itself
        let mut items: Vec<&NavigationItem> = Vec::new();
        let ancestry = if self.ancestry.is_empty() {
            &self.items
        } else {
            &self.ancestry
        };
        let _ = recurse(ancestry, url, &mut items);
        items.into_iter().rev().cloned().collect()
    }

    /// Returns an iterator over all navigation items in pre-order.
    pub fn iter(&self) -> Iter<'_> {
        Iter::new(&self.items)
    }

    /// The flat page list is returned in navigation order.
    pub fn pages(&self) -> Vec<&NavigationItem> {
        let mut pages = self
            .iter()
            .filter(|item| item.meta.is_some())
            .collect::<Vec<_>>();
        if self.headless_included {
            pages.extend(
                Iter::new(&self.omitted).filter(|item| item.meta.is_some()),
            );
        }
        pages
    }

    /// Return the next page for the given page in pre-order, if any.
    pub fn next_page(&self, page: &Page) -> Option<NavigationItem> {
        self.next_page_for_url(&page.url)
    }

    /// Returns the next page after a URL in pre-order, if any.
    pub fn next_page_for_url(&self, url: &str) -> Option<NavigationItem> {
        for group in self.connected_groups() {
            let mut found = false;
            for item in Iter::new(group).filter(|item| {
                !self.page_only_connections || item.meta.is_some()
            }) {
                if found {
                    if item.url.is_some() {
                        return Some(item.clone());
                    }
                    continue;
                }
                if item.url.as_deref() == Some(url) {
                    found = true;
                }
            }
        }
        None
    }

    /// Return the previous page for the given page in pre-order, if any.
    pub fn previous_page(&self, page: &Page) -> Option<NavigationItem> {
        self.previous_page_for_url(&page.url)
    }

    /// Returns the previous page before a URL in pre-order, if any.
    pub fn previous_page_for_url(&self, url: &str) -> Option<NavigationItem> {
        for group in self.connected_groups() {
            let mut prev: Option<NavigationItem> = None;
            for item in Iter::new(group).filter(|item| {
                !self.page_only_connections || item.meta.is_some()
            }) {
                if item.url.as_deref() == Some(url) {
                    return prev;
                }
                if item.url.is_some() {
                    prev = Some(item.clone());
                }
            }
        }
        None
    }

    /// Visible navigation and hidden sections are traversed independently.
    fn connected_groups(&self) -> impl Iterator<Item = &[NavigationItem]> {
        std::iter::once(self.items.as_slice()).chain(
            self.omitted
                .iter()
                .filter(|item| item.url.is_none())
                .map(|item| item.children.as_slice()),
        )
    }
}

// ----------------------------------------------------------------------------
// Trait implementations
// ----------------------------------------------------------------------------

impl Value for Navigation {}

// ----------------------------------------------------------------------------

impl NavigationResolution {
    /// Returns the explicit title assigned to the page's first occurrence.
    pub fn title(&self, source: &SourcePath) -> Option<&str> {
        self.title_overrides.get(source).map(String::as_str)
    }

    /// Applies ordered navigation contributions without mutating the base.
    pub fn contribute(&self, contributions: &[NavigationContribution]) -> Self {
        let mut navigation = self.navigation.clone();
        let mut items = navigation.items.as_ref().clone();
        for contribution in contributions {
            let _ = attach_contribution(&mut items, contribution, 0);
        }
        navigation.hash = navigation_hash(&items);
        navigation.items = Arc::new(items);
        Self {
            navigation,
            title_overrides: Arc::clone(&self.title_overrides),
        }
    }
}

impl Value for NavigationResolution {}

// ----------------------------------------------------------------------------

impl From<Vec<Page>> for Navigation {
    /// Creates a navigation from pages.
    ///
    /// This mirrors the functionality of auto-populated navigation that MkDocs
    /// provides. In the future, we intend to refactor this into a more flexible
    /// system that allows for custom and modular navigation structures, but for
    /// now, compatibility is key.
    fn from(pages: Vec<Page>) -> Self {
        let mut items: Vec<NavigationItem> = Vec::new();

        // Sort pages by the exact same method that MkDocs uses.
        let mut pages = pages;
        pages.sort_by_key(|page| source_sort_key(page.source()));

        // There can only be pages, no URLs, since we're auto-populating the
        // navigation from the files in the docs directory
        for page in pages {
            let source = page.source();
            let file = source.file_name();

            // Now, first obtain the subsection in which we need to insert the
            // page. If there are no parents, we insert it at the top level.
            let mut section = &mut items;
            for component in
                source.parent().iter().flat_map(SourcePath::components)
            {
                let title = to_title(component);

                // Next, we try to find an existing section with the same title.
                // If we find one, we descend into it, otherwise, we create.
                let mut iter = section.iter();
                if let Some(index) =
                    iter.position(|item| item.title.as_ref() == Some(&title))
                {
                    section = &mut section[index].children;
                } else {
                    section.push(NavigationItem {
                        title: Some(title),
                        url: None,
                        canonical_url: None,
                        meta: None,
                        children: Vec::new(),
                        is_index: false,
                        active: false,
                    });

                    // We just inserted an item, so it's safe to unwrap
                    let item = section.last_mut().expect("invariant");
                    section = &mut item.children;
                }
            }

            // Insert page into the section
            section.push(NavigationItem {
                title: Some(page.title.clone()),
                url: Some(page.url.clone()),
                canonical_url: page.canonical_url.clone(),
                meta: Some(page.meta.clone()),
                children: Vec::new(),
                is_index: is_index(file),
                active: false,
            });
        }

        // Precompute hash
        let hash = navigation_hash(&items);

        // Determine homepage and return navigation
        Self {
            homepage: items.iter().find(|item| item.is_index).cloned(),
            items: Arc::new(items),
            hash,
            generation: 0,
            omitted: Arc::default(),
            headless_included: false,
            ancestry: Arc::default(),
            page_only_connections: false,
        }
    }
}

// ----------------------------------------------------------------------------

impl<'a> IntoIterator for &'a Navigation {
    type Item = &'a NavigationItem;
    type IntoIter = Iter<'a>;

    /// Returns an iterator over all navigation items in pre-order.
    fn into_iter(self) -> Self::IntoIter {
        Iter::new(&self.items)
    }
}

// ----------------------------------------------------------------------------
// Functions
// ----------------------------------------------------------------------------

/// A source path is looked up like MkDocs' `PurePath(path).as_posix()`.
///
/// Single dots and repeated separators are ignored during lookup. Parent
/// segments, queries, and fragments are not resolved, and the original URL is
/// retained when no page is found.
fn navigation_source(url: &str) -> Option<SourcePath> {
    let path = Path::new(url);
    SourcePath::from_path(path.strip_prefix(".").unwrap_or(path)).ok()
}

/// Attaches page facts while preserving first-occurrence title provenance.
fn resolve_items(
    items: &mut [NavigationItem], pages: &HashMap<String, Page>,
    seen: &mut HashSet<SourcePath>,
    title_overrides: &mut HashMap<SourcePath, String>,
) {
    for item in items {
        // Here, we differ from MkDocs, in that navigation items can or cannot
        // have URLs, since we model sections and pages with the same data type.
        if let Some(url) = &item.url
            && let Some(source) = navigation_source(url)
            && let Some(page) = pages.get(source.as_str())
        {
            let source = page.source().clone();
            if seen.insert(source.clone())
                && let Some(title) = &mut item.title
            {
                if let Some(rendered) = page.rendered_navigation_title() {
                    rendered.clone_into(title);
                }
                title_overrides.insert(source, title.clone());
            }

            item.url = Some(page.url.clone());
            item.canonical_url.clone_from(&page.canonical_url);
            item.is_index = is_index(page.source().file_name());
            if item.title.is_none() {
                item.title = Some(page.title.clone());
            }
            item.meta = Some(page.meta.clone());
        }

        // Resolve children in pre-order, matching MkDocs' first-page
        // occurrence semantics for duplicate references.
        resolve_items(&mut item.children, pages, seen, title_overrides);
    }
}

/// Attaches a contribution next to its owning index's first occurrence.
fn attach_contribution(
    items: &mut Vec<NavigationItem>, contribution: &NavigationContribution,
    depth: usize,
) -> bool {
    for index in 0..items.len() {
        if items[index].url.as_deref() == Some(&contribution.index_url) {
            if items[index].is_index {
                if depth == 0 && !contribution.allow_root {
                    return true;
                }
                items.splice((index + 1)..=index, contribution.items.clone());
            } else {
                items[index].children.extend(contribution.items.clone());
            }
            return true;
        }
        if attach_contribution(
            &mut items[index].children,
            contribution,
            depth + 1,
        ) {
            return true;
        }
    }
    false
}

// ----------------------------------------------------------------------------

/// Returns the MkDocs navigation sort key for one validated source path.
pub fn source_sort_key(source: &SourcePath) -> (Vec<String>, bool, String) {
    let file = source.file_name().to_owned();
    let components = source
        .parent()
        .iter()
        .flat_map(SourcePath::components)
        .map(ToOwned::to_owned)
        .collect();
    (components, !is_index(&file), file)
}

/// Returns whether the given file name is an index file.
fn is_index(path: &str) -> bool {
    matches!(
        path.rsplit('/').next(),
        Some(
            "index.md"
                | "README.md"
                | "index.ipynb"
                | "README.ipynb"
                | "index.py"
                | "README.py"
        )
    )
}

/// Hash the navigation structure that can affect page templates.
fn navigation_hash(items: &[NavigationItem]) -> u64 {
    let mut hasher = DefaultHasher::default();
    items.hash(&mut hasher);
    hasher.finish()
}

/// Computes a page title from a file name, replicating MkDocs' behavior.
pub fn to_title(component: &str) -> String {
    let title = component.trim_end_matches(".md").replace(['-', '_'], " ");
    let first = title.chars().next().unwrap_or_default();

    // Only uppercase first character if it's an ASCII character, and keep
    // other languages like Chinese as-is
    if title.to_lowercase() == title && first.is_ascii_alphabetic() {
        first.to_uppercase().to_string() + &title[1..]
    } else {
        title
    }
}

fn extract_shared_items(
    value: &Bound<'_, PyAny>,
) -> PyResult<Arc<Vec<NavigationItem>>> {
    value.extract::<Vec<NavigationItem>>().map(Arc::new)
}

// ----------------------------------------------------------------------------
// Tests
// ----------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use ahash::HashMap;
    use std::sync::Arc;

    use crate::path::SourcePath;

    use super::{
        navigation_hash, source_sort_key, to_title, Navigation,
        NavigationContribution, NavigationItem, NavigationResolution,
    };

    #[test]
    fn test_clone_shares_immutable_data() {
        let nav = Navigation {
            items: Arc::new(Vec::new()),
            homepage: None,
            hash: 0,
            generation: 0,
            omitted: Arc::default(),
            headless_included: false,
            ancestry: Arc::default(),
            page_only_connections: false,
        };

        let clone = nav.clone();

        assert!(Arc::ptr_eq(&nav.items, &clone.items));
    }

    #[test]
    fn serialization_omits_internal_generation() {
        let nav = Navigation {
            items: Arc::new(Vec::new()),
            homepage: None,
            hash: navigation_hash(&[]),
            generation: 0,
            omitted: Arc::default(),
            headless_included: false,
            ancestry: Arc::default(),
            page_only_connections: false,
        };

        let value = serde_json::to_value(nav).expect("invariant");
        assert!(value.get("generation").is_none());
        assert!(value.get("hash").is_some());
    }

    /// https://github.com/zensical/zensical/issues/66
    #[test]
    fn test_to_title() {
        assert_eq!(to_title("hello-world"), "Hello world");
        assert_eq!(to_title("编译器笔记"), "编译器笔记");
    }

    #[test]
    fn source_sorting_places_index_before_siblings() {
        let mut sources = [
            "guide/zebra.md".parse::<SourcePath>().unwrap(),
            "guide/index.md".parse().unwrap(),
            "guide/café.md".parse().unwrap(),
        ];
        sources.sort_by_key(source_sort_key);

        assert_eq!(sources[0].as_str(), "guide/index.md");
        assert_eq!(sources[1].as_str(), "guide/café.md");
        assert_eq!(sources[2].as_str(), "guide/zebra.md");
    }

    #[test]
    fn contributes_items_beside_a_nested_index_immutably() {
        let index = NavigationItem {
            title: Some("Journal".into()),
            url: Some("blog/".into()),
            canonical_url: None,
            meta: None,
            children: Vec::new(),
            is_index: true,
            active: false,
        };
        let base = NavigationResolution {
            navigation: Navigation {
                items: Arc::new(vec![NavigationItem {
                    title: Some("Blog".into()),
                    url: None,
                    canonical_url: None,
                    meta: None,
                    children: vec![index],
                    is_index: false,
                    active: false,
                }]),
                homepage: None,
                hash: 0,
                generation: 0,
                omitted: Arc::default(),
                headless_included: false,
                ancestry: Arc::default(),
                page_only_connections: false,
            },
            title_overrides: Arc::new(HashMap::default()),
        };
        let result = base.contribute(&[NavigationContribution {
            index_url: "blog/".into(),
            allow_root: false,
            items: vec![NavigationItem {
                title: Some("Archive".into()),
                url: None,
                canonical_url: None,
                meta: None,
                children: Vec::new(),
                is_index: false,
                active: false,
            }],
        }]);

        assert_eq!(base.navigation.items[0].children.len(), 1);
        assert_eq!(result.navigation.items[0].children.len(), 2);
        assert_eq!(
            result.navigation.items[0].children[1].title.as_deref(),
            Some("Archive")
        );
    }
}
