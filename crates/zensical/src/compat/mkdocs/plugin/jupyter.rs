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

//! Notebook page selection and upstream nbconvert rendering.

use anyhow::{Context, Result};
use pyo3::types::PyAnyMethods;
use pyo3::{FromPyObject, Python};
use std::path::Path;

use crate::config::plugins::JupyterPlugin;
use crate::path::SourcePath;
use crate::structure::dynamic::Dynamic;
use crate::structure::markdown::Markdown;
use crate::structure::toc::Section;
use std::collections::BTreeMap;

use super::meta;

/// HTML, TOC, and optional heading returned by the notebook converter.
#[derive(FromPyObject)]
#[pyo3(from_item_all)]
struct Notebook {
    content: String,
    toc: Vec<Section>,
    title: Option<String>,
    meta: BTreeMap<String, Dynamic>,
}

/// Whether the configured plugin claims a file.
pub fn matches(config: &JupyterPlugin, path: &Path) -> Result<bool> {
    if !config.is_enabled() {
        return Ok(false);
    }
    let options = serde_json::to_string(&config.config)?;
    let path = path.to_string_lossy();
    Ok(Python::attach(|py| {
        py.import("zensical.compat.jupyter")?
            .call_method1("matches", (path.as_ref(), options))?
            .extract::<bool>()
    })?)
}

/// Convert a notebook with the upstream nbconvert implementation.
pub fn render(
    config: &JupyterPlugin, path: &Path, source: &SourcePath, url: &str,
    meta: BTreeMap<String, Dynamic>, page_title: &str,
    navigation_title: Option<&str>,
) -> Result<(Markdown, Option<String>)> {
    let options = serde_json::to_string(&config.config)?;
    let path = path.to_string_lossy();
    let metadata = serde_json::to_string(&meta)?;
    let notebook = Python::attach(|py| {
        py.import("zensical.compat.jupyter")?
            .call_method1(
                "render",
                (
                    path.as_ref(),
                    options,
                    source.as_str(),
                    url,
                    metadata,
                    page_title,
                    navigation_title,
                ),
            )?
            .extract::<Notebook>()
    })?;
    let title = if let Some(title) = navigation_title {
        if config.uses_site_markdown() {
            notebook.title.or_else(|| Some(title.to_owned()))
        } else {
            Some(title.to_owned())
        }
    } else {
        notebook
            .meta
            .get("title")
            .filter(|value| !matches!(value, Dynamic::Null))
            .map(ToString::to_string)
            .or(notebook.title)
    };
    Ok((
        Markdown::from_html(notebook.content, notebook.toc, notebook.meta),
        title,
    ))
}

/// Extracts page frontmatter for the shared native metadata parser.
pub fn front_matter(
    source: &SourcePath, path: &Path,
) -> Result<Option<meta::Document>> {
    let path = path.to_string_lossy();
    let markdown = Python::attach(|py| {
        py.import("zensical.compat.jupyter")?
            .call_method1("front_matter", (path.as_ref(),))?
            .extract::<Option<String>>()
    })?;
    // Ranges are measured within the extracted Markdown cell.
    match markdown {
        Some(markdown) => {
            meta::front_matter(source, &markdown).map(|(_, document)| document)
        }
        None => Ok(None),
    }
    .with_context(|| format!("error reading notebook page metadata '{source}'"))
}

/// Evict stale notebook cache entries after a complete build.
pub fn finalize(config: &JupyterPlugin, docs_root: &Path) -> Result<()> {
    if !config.is_enabled() {
        return Ok(());
    }
    let options = serde_json::to_string(&config.config)?;
    let docs_root = docs_root.to_string_lossy();
    Python::attach(|py| {
        py.import("zensical.compat.jupyter")?
            .call_method1("finalize", (docs_root.as_ref(), options))?;
        Ok::<_, pyo3::PyErr>(())
    })?;
    Ok(())
}
