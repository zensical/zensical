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

//! Plugin settings.

use pyo3::FromPyObject;
use serde::Serialize;
use std::collections::BTreeMap;

use crate::structure::dynamic::Dynamic;

mod api_autonav;
mod autoapi;
mod blog;
mod git_authors;
mod git_revision_date_localized;
mod llmstxt;
mod meta_descriptions;
mod nav_weight;
mod optimize;
mod privacy;
mod rss;
mod social;
mod tags;

pub use api_autonav::{ApiAutonavConfig, ApiAutonavPlugin};
pub use autoapi::AutoApiPlugin;
pub use blog::{BlogPlugin, BlogPluginConfig, CategorySort, ExcerptPolicy};
pub use git_authors::{GitAuthorsPlugin, GitAuthorsPluginConfig};
pub use git_revision_date_localized::{
    GitRevisionDateLocalizedPlugin, GitRevisionDateLocalizedPluginConfig,
};
pub use llmstxt::{LlmstxtPlugin, LlmstxtPluginConfig};
pub use meta_descriptions::{
    MetaDescriptionsPlugin, MetaDescriptionsPluginConfig,
};
pub use nav_weight::{NavWeightPlugin, NavWeightPluginConfig};
pub use optimize::{OptimizePlugin, OptimizePluginConfig};
pub use privacy::{PrivacyPlugin, PrivacyPluginConfig};
pub use rss::{RssDateConfig, RssPlugin, RssPluginConfig};
pub use social::{SocialPlugin, SocialPluginConfig, SocialPluginInstance};
pub use tags::{
    python_bool, python_float, python_scalar, TagsListingConfig, TagsPlugin,
    TagsPluginConfig,
};

// ----------------------------------------------------------------------------
// Structs
// ----------------------------------------------------------------------------

/// Plugin settings.
///
/// This data type includes configuration for functionality that is implemented
/// as part of plugins in MkDocs. Right now, this is only a small subset, and
/// only provided for compatibility with our templates. We'll replace this with
/// the module system in the near future.
///
/// Also note that we require the plugins to be set, which is ensured by the
/// configuration parser that is currently implemented in Python.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct Plugins {
    /// Git authorship settings.
    #[serde(rename = "git-authors")]
    pub git_authors: GitAuthorsPlugin,
    /// Localized Git revision and creation dates.
    #[serde(rename = "git-revision-date-localized")]
    pub git_revision_date_localized: GitRevisionDateLocalizedPlugin,
    /// Autorefs plugin, when explicitly configured.
    #[pyo3(default)]
    #[serde(skip_serializing_if = "Option::is_none")]
    pub autorefs: Option<AutorefsPlugin>,
    /// Mike plugin, when explicitly configured or used for this build.
    #[pyo3(default)]
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mike: Option<MikePlugin>,
    /// AutoAPI generator.
    pub autoapi: AutoApiPlugin,
    /// API autonav generator.
    pub api_autonav: ApiAutonavPlugin,
    /// Search plugin.
    pub search: SearchPlugin,
    /// Material meta plugin.
    pub meta: MetaPlugin,
    /// Automatic meta descriptions plugin.
    pub meta_descriptions: MetaDescriptionsPlugin,
    /// File exclusion plugin.
    pub exclude: ExcludePlugin,
    /// Redirects plugin.
    pub redirects: RedirectsPlugin,
    /// Minify plugin.
    pub minify: MinifyPlugin,
    /// Material tags plugin instances.
    pub tags: TagsPlugin,
    /// Material blog plugin instances.
    pub blogs: BlogPlugin,
    /// RSS feed plugin instances.
    pub rss: RssPlugin,
    /// Material social plugin instances.
    pub social: SocialPlugin,
    /// LLM text output plugin.
    pub llmstxt: LlmstxtPlugin,
    /// Literate navigation plugin.
    pub literate_nav: LiterateNavPlugin,
    /// Awesome navigation plugin.
    pub awesome_nav: AwesomeNavPlugin,
    /// Navigation weight plugin.
    pub nav_weight: NavWeightPlugin,
    /// Offline plugin.
    pub offline: OfflinePlugin,
    /// Ordered Material privacy plugin instances.
    pub privacy: PrivacyPlugin,
    /// Ordered Material optimize plugin instances.
    pub optimize: OptimizePlugin,
    /// mkdocs-jupyter compatibility plugin, when configured.
    #[pyo3(default)]
    #[serde(skip_serializing_if = "Option::is_none")]
    pub jupyter: Option<JupyterPlugin>,
}

/// Notebook page settings retained for the Python nbconvert boundary.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct JupyterPlugin {
    /// Validated upstream options.
    pub config: BTreeMap<String, Dynamic>,
}

impl JupyterPlugin {
    /// Whether notebook admission is enabled.
    pub fn is_enabled(&self) -> bool {
        matches!(self.config.get("enabled"), Some(Dynamic::Bool(true)))
    }

    /// Whether Markdown cells are processed with the site's Markdown pipeline.
    pub fn uses_site_markdown(&self) -> bool {
        matches!(self.config.get("markdown_cell_processor"), Some(Dynamic::String(value)) if value == "mkdocs")
    }
}

// ----------------------------------------------------------------------------

/// Autorefs plugin.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct AutorefsPlugin {
    /// Plugin configuration.
    pub config: AutorefsPluginConfig,
}

/// Autorefs configuration, also used when mkdocstrings enables it implicitly.
#[derive(Clone, Debug, Default, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct AutorefsPluginConfig {
    /// Whether to select the closest of multiple primary targets.
    pub resolve_closest: bool,
    /// Whether link titles are enabled, automatic, or external-only.
    pub link_titles: AutorefsTitleSetting,
    /// Whether title HTML is stripped, or chosen based on theme features.
    pub strip_title_tags: AutorefsTitleSetting,
}

/// Boolean or named mode accepted by autorefs title settings.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[serde(untagged)]
pub enum AutorefsTitleSetting {
    /// Explicitly enable or disable the setting.
    Enabled(bool),
    /// Automatic behavior, or external-only titles.
    Mode(String),
}

impl Default for AutorefsTitleSetting {
    fn default() -> Self {
        Self::Mode("auto".into())
    }
}

// ----------------------------------------------------------------------------

/// Mike plugin.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct MikePlugin {
    /// Plugin configuration.
    pub config: MikePluginConfig,
}

/// Mike plugin configuration used by the theme.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct MikePluginConfig {
    /// Whether to show the version selector.
    pub version_selector: bool,
}

// ----------------------------------------------------------------------------

/// Awesome navigation plugin.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct AwesomeNavPlugin {
    /// Plugin configuration.
    pub config: AwesomeNavPluginConfig,
}

/// Awesome navigation plugin configuration.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct AwesomeNavPluginConfig {
    /// Whether awesome navigation is enabled.
    pub enabled: bool,
    /// Folder-relative configuration file name.
    pub filename: String,
    /// Configurable diagnostic levels.
    pub logs: AwesomeNavLogs,
}

/// Awesome navigation diagnostic levels.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct AwesomeNavLogs {
    /// Configured navigation replacement diagnostic.
    pub nav_override: Option<String>,
    /// Root title diagnostic.
    pub root_title: Option<String>,
    /// Root hiding diagnostic.
    pub root_hide: Option<String>,
    /// Unmatched pattern diagnostic.
    pub no_matches: Option<String>,
}

// ----------------------------------------------------------------------------

/// Literate navigation plugin.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct LiterateNavPlugin {
    /// Plugin configuration.
    pub config: LiterateNavPluginConfig,
}

/// Literate navigation plugin configuration.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct LiterateNavPluginConfig {
    /// Whether literate navigation is enabled.
    pub enabled: bool,
    /// Folder-relative navigation file name or path.
    pub nav_file: String,
    /// Whether an omitted index is inserted first.
    pub implicit_index: bool,
    /// Markdown indentation width used for navigation lists.
    pub tab_length: usize,
}

// ----------------------------------------------------------------------------

/// Material meta plugin.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct MetaPlugin {
    /// Plugin configuration.
    pub config: MetaPluginConfig,
}

/// Material meta plugin configuration.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct MetaPluginConfig {
    /// Whether metadata inheritance is enabled.
    pub enabled: bool,
    /// Name of metadata files inside the documentation tree.
    pub meta_file: String,
}

// ----------------------------------------------------------------------------

/// File exclusion plugin.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct ExcludePlugin {
    /// Plugin configuration.
    pub config: ExcludePluginConfig,
}

/// File exclusion plugin configuration.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct ExcludePluginConfig {
    /// Whether file exclusion is enabled.
    pub enabled: bool,
    /// Glob patterns matched against source paths.
    pub glob: Vec<String>,
    /// Python regular expressions matched at the start of source paths.
    pub regex: Vec<String>,
}

// ----------------------------------------------------------------------------

/// Redirects plugin.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct RedirectsPlugin {
    /// Plugin configuration.
    pub config: RedirectsPluginConfig,
}

/// Redirects plugin configuration.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct RedirectsPluginConfig {
    /// Whether redirects are enabled.
    pub enabled: bool,
    /// Source-to-target redirect mappings.
    pub redirect_maps: BTreeMap<String, String>,
}

// ----------------------------------------------------------------------------

/// Minify plugin.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct MinifyPlugin {
    /// Plugin configuration.
    pub config: MinifyPluginConfig,
}

/// Minify plugin configuration.
#[allow(clippy::struct_excessive_bools)]
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct MinifyPluginConfig {
    /// Whether the plugin is enabled.
    pub enabled: bool,
    /// Whether rendered HTML is minified.
    pub minify_html: bool,
    /// Whether selected JavaScript assets are minified.
    pub minify_js: bool,
    /// Whether selected CSS assets are minified.
    pub minify_css: bool,
    /// Whether inline JavaScript is minified.
    pub minify_inline_js: bool,
    /// Whether inline CSS is minified.
    pub minify_inline_css: bool,
    /// JavaScript asset paths or patterns.
    pub js_files: Vec<String>,
    /// CSS asset paths or patterns.
    pub css_files: Vec<String>,
    /// HTML minification options.
    pub htmlmin_opts: HtmlMinOptions,
    /// Whether asset names include a hash of their emitted contents.
    pub cache_safe: bool,
}

/// HTML options accepted by mkdocs-minify-plugin.
#[allow(clippy::struct_excessive_bools)]
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct HtmlMinOptions {
    /// Whether ordinary HTML comments are removed.
    pub remove_comments: bool,
    /// Whether newline-containing whitespace-only text is removed.
    pub remove_empty_space: bool,
    /// Whether all whitespace-only text is removed.
    pub remove_all_empty_space: bool,
    /// Whether empty attribute values are collapsed.
    pub reduce_empty_attributes: bool,
    /// Whether HTML boolean attribute values are collapsed.
    pub reduce_boolean_attributes: bool,
    /// Whether optional attribute quotes are removed.
    pub remove_optional_attribute_quotes: bool,
    /// Whether character references in attributes are decoded when safe.
    pub convert_charrefs: bool,
    /// Whether the preservation marker attribute remains in output.
    pub keep_pre: bool,
    /// Elements whose contents are preserved verbatim.
    pub pre_tags: Vec<String>,
    /// Attribute marking an element or attribute value for preservation.
    pub pre_attr: String,
}

/// Search plugin.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct SearchPlugin {
    /// Plugin configuration.
    pub config: SearchPluginConfig,
}

/// Search plugin configuration.
///
/// This second layer is necessary to make our templates compatible with
/// Material for MkDocs, since MkDocs exposes the search plugin instance.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct SearchPluginConfig {
    /// Whether the search plugin is enabled.
    pub enabled: bool,
    /// Tokenizer separator.
    pub separator: String,
}

// ----------------------------------------------------------------------------

/// Offline plugin.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct OfflinePlugin {
    /// Plugin configuration.
    pub config: OfflinePluginConfig,
}

/// Offline plugin configuration.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct OfflinePluginConfig {
    /// Whether the offline plugin is enabled.
    pub enabled: bool,
}
