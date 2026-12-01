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

//! Configuration for Git authorship.

use pyo3::FromPyObject;
use serde::Serialize;

/// Git authors plugin.
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct GitAuthorsPlugin {
    /// Plugin configuration.
    pub config: GitAuthorsPluginConfig,
}

/// Blame selection and authorship presentation settings.
#[allow(clippy::struct_excessive_bools)]
#[derive(Clone, Debug, Hash, FromPyObject, Serialize)]
#[pyo3(from_item_all)]
pub struct GitAuthorsPluginConfig {
    /// Whether authorship is resolved.
    pub enabled: bool,
    /// Whether authorship is resolved during serve.
    pub enabled_on_serve: bool,
    /// Whether contribution percentages are displayed.
    pub show_contribution: bool,
    /// Whether site line counts are displayed.
    pub show_line_count: bool,
    /// Whether author names are linked.
    pub show_email_address: bool,
    /// Whether commit co-authors are included.
    pub add_co_authors: bool,
    /// Link format with email and name placeholders.
    pub href: String,
    /// Whether empty source lines are counted.
    pub count_empty_lines: bool,
    /// Whether repository failures are replaced with empty summaries.
    pub fallback_to_empty: bool,
    /// Documentation-relative exclusion patterns.
    pub exclude: Vec<String>,
    /// Email addresses whose contributions are ignored.
    pub ignore_authors: Vec<String>,
    /// Configuration-relative file of ignored revisions.
    pub ignore_commits: String,
    /// Whether authors are sorted by name or contribution.
    pub sort_authors_by: String,
    /// Minimum contribution percentage for a page with multiple authors.
    pub authorship_threshold_percent: u8,
    /// Whether fallback diagnostics are emitted as warnings.
    pub strict: bool,
}
