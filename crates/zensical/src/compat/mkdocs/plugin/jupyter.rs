// Copyright (c) 2025-2026 Zensical and contributors
// SPDX-License-Identifier: MIT

//! Notebook page selection and upstream nbconvert rendering.

use anyhow::Result;
use pyo3::types::PyAnyMethods;
use pyo3::{FromPyObject, Python};
use std::path::Path;

use crate::config::plugins::JupyterPlugin;
use crate::structure::dynamic::Dynamic;
use crate::structure::markdown::Markdown;
use crate::structure::toc::Section;
use std::collections::BTreeMap;

/// HTML, TOC, and optional heading returned by the notebook converter.
#[derive(FromPyObject)]
#[pyo3(from_item_all)]
struct Notebook {
    content: String,
    toc: Vec<Section>,
    title: Option<String>,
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
    config: &JupyterPlugin, path: &Path, meta: BTreeMap<String, Dynamic>,
) -> Result<(Markdown, Option<String>)> {
    let options = serde_json::to_string(&config.config)?;
    let path = path.to_string_lossy();
    let notebook = Python::attach(|py| {
        py.import("zensical.compat.jupyter")?
            .call_method1("render", (path.as_ref(), options))?
            .extract::<Notebook>()
    })?;
    Ok((
        Markdown::from_html(notebook.content, notebook.toc, meta),
        notebook.title,
    ))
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
