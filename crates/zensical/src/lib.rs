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

//! Zensical Python bindings.

#![allow(clippy::default_constructed_unit_structs)]
#![allow(clippy::doc_markdown)]
#![allow(clippy::missing_errors_doc)]
#![allow(clippy::needless_pass_by_value)]

use crossbeam::channel::unbounded;
use jiff::tz::TimeZone;
use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::types::{PyModule, PyModuleMethods};
use pyo3::{
    pyfunction, pymodule, wrap_pyfunction, Bound, FromPyObject, PyResult,
    Python,
};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::process;
use std::time::{Duration, Instant};
use std::{fs, io, thread};

use zrx::id::Id;
use zrx::stream::{self, Advance, Change, Key, Runner};

mod compat;
mod config;
pub mod path;
mod python;
mod server;
mod structure;
mod template;
mod watcher;
mod workflow;

use compat::mkdocs::plugin::{jupyter, meta, optimize};
use config::Config;
use path::SourcePath;
use server::{create_server, PreviewServer, ServeOptions};
use watcher::{Batch, Message, Watcher};
use workflow::{create_workflow, Configuration, Input, SourcesReady};

// ----------------------------------------------------------------------------
// Enums
// ----------------------------------------------------------------------------

/// Build mode.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Mode {
    /// Build the project once.
    Build(BuildOptions),
    /// Build the project continuously.
    Serve(ServeOptions, u64),
}

// ----------------------------------------------------------------------------
// Structs
// ----------------------------------------------------------------------------

/// Build options.
#[derive(Clone, Debug, FromPyObject, PartialEq, Eq)]
#[pyo3(from_item_all)]
pub struct BuildOptions {
    /// Whether to clean the cache directory before building.
    pub clean: Option<bool>,
    /// Whether to enable strict mode and abort on warnings.
    pub strict: Option<bool>,
}

// ----------------------------------------------------------------------------
// Functions
// ----------------------------------------------------------------------------

/// Setup tracing if enabled.
#[cfg(feature = "tracing")]
fn setup_tracing() -> tracing_chrome::FlushGuard {
    use tracing_subscriber::layer::SubscriberExt;
    use tracing_subscriber::Registry;
    let (chrome_layer, guard) = tracing_chrome::ChromeLayerBuilder::new()
        .file("trace.json")
        .include_args(true)
        .include_locations(true)
        .build();

    // Create and subscribe tracing subscriber
    let subscriber = Registry::default().with(chrome_layer);
    let _ = tracing::subscriber::set_global_default(subscriber);
    guard
}

/// Wait until the file at the given path is touched.
///
/// During the wait we also poll for Python signal handling so a keyboard
/// interrupt (Ctrl‑C) can abort the blocking loop.
fn wait_for_touch(path: &Path) -> io::Result<bool> {
    let last = fs::metadata(path)?.modified()?;
    loop {
        thread::sleep(Duration::from_millis(250));
        if last < fs::metadata(path)?.modified()? {
            break;
        }

        // Allow Python to handle signals (e.g., Ctrl+C)
        if Python::attach(|py| py.check_signals().is_err()) {
            println!("Received interrupt, exiting");
            process::exit(1);
        }
    }
    Ok(true)
}

/// Clears the contents of a directory without removing the directory itself.
fn clear_dir(dir: &Path) -> io::Result<()> {
    for entry in std::fs::read_dir(dir)? {
        let path = entry?.path();

        // Only remove non-hidden paths (not starting with `.`) to match
        // MkDocs' behavior. This allows users to track the (empty) site folder
        // by adding a `.gitkeep` file within it.
        if !path
            .file_name()
            .and_then(|name| name.to_str())
            .is_some_and(|name| name.starts_with('.'))
        {
            if path.is_dir() {
                std::fs::remove_dir_all(&path)?;
            } else {
                std::fs::remove_file(&path)?;
            }
        }
    }
    Ok(())
}

/// Run the build process.
#[allow(clippy::too_many_lines)]
fn run(config_file: &PathBuf, mode: Mode) -> PyResult<bool> {
    #[cfg(feature = "tracing")]
    let _guard = setup_tracing();

    // In case the configuration changes, we recreate the entire workspace and
    // scheduler. Once we have the module system set up, this will be tightly
    // integrated and not necessary anymore, since partial rebuilds of the
    // network of tasks will be supported.
    let mut config = match Config::new(config_file) {
        Ok(config) => config,
        // If we're already serving (seq > 0), a previous build succeeded, so
        // we can wait for the config file to be fixed and retry. On the first
        // run (seq == 0) we exit immediately, just like `build` does.
        Err(err) if matches!(&mode, Mode::Serve(_, seq) if *seq > 0) => {
            println!("[error] Failed to load configuration: {err}");
            return wait_for_touch(config_file).map_err(Into::into);
        }
        Err(err) => return Err(err.into()),
    };

    // Determine if strict mode is enabled
    let strict = match &mode {
        Mode::Build(options) => {
            options.strict.unwrap_or(false) || config.project.strict
        }
        Mode::Serve(_, _) => false,
    };

    // Strict builds must be aborted on configuration warnings before output is cleaned.
    if strict && !config.project.config_warnings.is_empty() {
        return Err(PyRuntimeError::new_err(format!(
            "Configuration warnings in strict mode: {}",
            config.project.config_warnings.join("; ")
        )));
    }

    // Clean cache directory if requested
    if let Mode::Build(options) = &mode
        && options.clean.unwrap_or(false)
    {
        let cache_dir = config.get_cache_dir();
        if cache_dir.exists() {
            std::fs::remove_dir_all(&cache_dir)
                .expect("cache directory could not be removed");
        }
    }

    // Always clean site directory before building for now - we're working on
    // true differential builds, which will also include cleaning up old files
    // that are not needed anymore but for now, we just remove everything, like
    // MkDocs does it, but not the directory itself, see https://t.ly/Lrjdx
    let site_dir = config.output_root().as_path().to_owned();
    if site_dir.exists() {
        clear_dir(&site_dir).expect("site directory could not be cleaned");
    }

    config.api = std::sync::Arc::new(
        compat::mkdocs::apidocs::Snapshot::new(&config, strict)
            .map_err(|error| PyRuntimeError::new_err(format!("{error:#}")))?,
    );
    // Source edits must invalidate generated-page rendering, even when the
    // mkdocstrings directive itself remains identical.
    {
        use std::hash::{Hash, Hasher};
        let mut hash = std::hash::DefaultHasher::new();
        config.hash.hash(&mut hash);
        config.api.observed.hash(&mut hash);
        config.hash = hash.finish();
    }

    // Resolve the metadata pipeline once for the workflow and provider
    // boundary. Provider admission remains a revision-fact workaround, so
    // share the module-owned value across both sides.
    let meta = meta::Meta::new(&config);

    // Create workflow runner and acquire its source input
    let optimize = optimize::Optimize::new(&config);
    let workflow = create_workflow(
        &config,
        strict,
        matches!(&mode, Mode::Serve(_, _)),
        meta.clone(),
        optimize.clone(),
    )
    .map_err(|error| PyRuntimeError::new_err(format!("{error:#}")))?;
    let mut runner = workflow
        .runner()
        .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
    let mut input = runner
        .input::<Input>()
        .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
    let mut sources_ready = runner
        .input::<SourcesReady>()
        .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
    let configuration = runner
        .input::<Configuration>()
        .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
    let mut revision = configuration
        .begin()
        .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
    revision
        .insert(
            std::iter::empty().collect::<Key<Id>>(),
            Configuration::new(config.clone(), strict),
        )
        .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
    let _configuration = revision
        .seal()
        .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
    let _run = runner
        .settle()
        .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
    report_failures(&runner)?;
    // Create channel for reload notifications
    let (sender, receiver) = unbounded();

    // Keep the server alive for this run. Dropping it joins its thread so a
    // configuration or dependency change can safely bind the address again.
    let server = match &mode {
        Mode::Build(_) => None,
        Mode::Serve(options, seq) => {
            let (server, addrs) =
                create_server(&config, receiver, options.clone());
            if *seq == 0 {
                for addr in addrs {
                    println!("Serving {} on http://{addr}", site_dir.display());
                }
            } else {
                println!("Reloading...");
            }
            Some(server)
        }
    };
    let waker = server.as_ref().map(PreviewServer::waker);

    let serve = matches!(mode, Mode::Serve(_, _));
    let mut watcher = Watcher::new(&config, serve, sender, waker.clone())?;
    let mut metadata = meta.setup(meta::Dependencies {
        docs: config.docs_root().clone(),
        context: config.project.docs_dir.clone(),
    });
    let mut snippets = BTreeMap::new();

    let finalize = |incremental| {
        if let Some(plugin) = &config.project.plugins.jupyter {
            jupyter::finalize(plugin, config.docs_root().as_path())
                .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
        }
        optimize
            .report(incremental)
            .map_err(|error| PyRuntimeError::new_err(format!("{error:#}")))
    };

    // Start the event loop. Each debounced watcher batch is admitted as one
    // source revision and fully settled before the next batch is accepted.
    println!("Build started");
    let time = Instant::now();
    let mut incremental = false;
    loop {
        match watcher.receive(Duration::from_millis(100))? {
            Some(Message::Batch(Batch {
                changes,
                sources_ready: discovered,
            })) => {
                let meta::Prepared { index, dependents } =
                    metadata.prepare(&changes).map_err(|error| {
                        PyRuntimeError::new_err(format!("{error:#}"))
                    })?;
                let mut dependents = BTreeMap::from_iter(dependents);

                // Until snippet dependencies are tracked, pages with Snippets
                // markers or include tags are rebuilt when a source changes.
                if serve {
                    dependents.extend(snippets.clone());
                    for change in &changes {
                        let key = match change {
                            Change::Insert(key, _) | Change::Remove(key) => key,
                        };

                        // Explicit changes win over retained page entries
                        dependents.remove(key);
                        snippets.remove(key);
                        if let Change::Insert(_, source) = change
                            && key[0].context() == config.project.docs_dir
                            && let Ok(path) =
                                key[0].location().parse::<SourcePath>()
                            && path.extension() == Some("md")
                            && config
                                .inclusion
                                .is_included(path.as_str(), serve)?
                            && config.has_snippets(&source.read_to_string()?)
                        {
                            snippets.insert(key.clone(), source.clone());
                        }
                    }
                }

                let dependents = dependents
                    .into_iter()
                    .map(|(key, source)| Change::Insert(key, source));
                let changes =
                    dependents.chain(changes).map(|change| match change {
                        Change::Insert(key, source) => Change::Insert(
                            key,
                            Input::new(source, index.clone()),
                        ),
                        Change::Remove(key) => Change::Remove(key),
                    });
                input = submit_sources(&mut runner, input, changes)
                    .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;

                let _run = runner
                    .settle()
                    .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
                report_failures(&runner)?;

                // Readiness is published after all pages from the initial
                // documentation scan have been processed, even for an empty site.
                if discovered {
                    let mut revision =
                        sources_ready.begin().map_err(|err| {
                            PyRuntimeError::new_err(err.to_string())
                        })?;
                    revision
                        .insert(std::iter::empty().collect(), SourcesReady)
                        .map_err(|err| {
                            PyRuntimeError::new_err(err.to_string())
                        })?;
                    sources_ready = revision.seal().map_err(|err| {
                        PyRuntimeError::new_err(err.to_string())
                    })?;
                    let _run = runner.settle().map_err(|err| {
                        PyRuntimeError::new_err(err.to_string())
                    })?;
                    report_failures(&runner)?;
                }
                // Serve keeps the watcher open. Finish the initial build after
                // discovery, then finish each batch of edits separately.
                if serve && (discovered || incremental) {
                    finalize(incremental)?;
                    incremental = true;
                }
            }
            None => {}
            Some(Message::Finished) => {
                finalize(false)?;
                let elapsed = time.elapsed().as_secs_f32();
                println!("Build finished in {elapsed:.2}s");
                break;
            }
            Some(Message::Restart) => {
                return Ok(true);
            }
        }

        // Allow Python to handle signals (e.g., Ctrl+C)
        if Python::attach(|py| py.check_signals().is_err()) {
            println!("Received interrupt, exiting");
            std::process::exit(0);
        }
    }

    // All good
    Ok(false)
}

/// Submits one source revision, draining the bounded input channel between
/// batches because the runner and the writer share a thread.
fn submit_sources(
    runner: &mut Runner<Id>, input: stream::Input<Id, Input>,
    mut changes: impl Iterator<Item = Change<Id, Input>>,
) -> Result<stream::Input<Id, Input>, stream::Error> {
    let mut revision = input.begin()?;
    while revision.emit_from(&mut changes)? != 0 {
        while !matches!(runner.advance()?, Advance::Idle) {}
    }
    revision.seal()
}

/// Returns the first unresolved operator failure owned by the workflow.
fn report_failures(runner: &Runner<Id>) -> PyResult<()> {
    if let Some(failure) = unresolved_failures(runner).first() {
        return Err(PyRuntimeError::new_err(failure.clone()));
    }
    Ok(())
}

/// Formats unresolved operator failures owned by the workflow.
fn unresolved_failures(runner: &Runner<Id>) -> Vec<String> {
    runner
        .errors()
        .iter()
        .map(|failure| format!("{:#}", failure.error()))
        .collect()
}

// ----------------------------------------------------------------------------

/// Builds the project.
#[pyfunction]
fn build(
    py: Python, config_file: PathBuf, options: BuildOptions,
) -> PyResult<()> {
    py.detach(|| {
        run(&config_file, Mode::Build(options))?;
        Ok(())
    })
}

/// Builds and serves the project.
#[pyfunction]
fn serve(
    py: Python, config_file: PathBuf, mut options: ServeOptions,
) -> PyResult<()> {
    let mut seq = 0;
    py.detach(|| loop {
        match run(&config_file, Mode::Serve(options.clone(), seq)) {
            Ok(true) => {
                options.open = false;
                seq += 1;
            }
            other => return other.map(|_| ()),
        }
    })
}

/// Checks a time zone against the database used for date conversion.
#[pyfunction]
fn _validate_timezone(zone: &str) -> PyResult<()> {
    TimeZone::get(zone)
        .map_err(|error| PyValueError::new_err(error.to_string()))?;
    Ok(())
}

/// Returns the current version.
#[pyfunction]
fn version() -> String {
    env!("CARGO_PKG_VERSION").to_string()
}

// ----------------------------------------------------------------------------

/// Expose Rust runtime to Python.
#[pymodule]
fn zensical(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(build, m)?)?;
    m.add_function(wrap_pyfunction!(serve, m)?)?;
    m.add_function(wrap_pyfunction!(_validate_timezone, m)?)?;
    m.add_function(wrap_pyfunction!(version, m)?)?;
    Ok(())
}

// ----------------------------------------------------------------------------
// Tests
// ----------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use std::fs;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Arc;
    use tempfile::tempdir;
    use zrx::id::Id;
    use zrx::stream::{Change, Workflow};

    use super::{clear_dir, submit_sources, unresolved_failures, Input};

    #[test]
    fn large_source_batch_settles_as_one_revision() {
        let processed = Arc::new(AtomicUsize::new(0));
        let workflow = Workflow::<Id>::build(|workflow| {
            let processed = processed.clone();
            let sources = workflow.input::<Input>();
            let output = sources.map(move |_: &Input| {
                processed.fetch_add(1, Ordering::Relaxed);
                true
            });
            workflow.output(&output);
        });
        let mut runner = workflow.runner().unwrap();
        let input = runner.input::<Input>().unwrap();
        let index = Arc::new(super::meta::Index::default());
        let count = 65_537;
        let changes = (0..count).map(|i| {
            let id: Id = format!("zri:file:::docs:{i}.txt:").parse().unwrap();
            let path = std::path::PathBuf::from(id.location().as_ref());
            let source = Input::new(path.into(), index.clone());
            Change::Insert(id.into(), source)
        });

        let _input = submit_sources(&mut runner, input, changes).unwrap();
        let run = runner.settle().unwrap();
        assert_eq!(run.report().settlements().len(), 1);
        assert_eq!(processed.load(Ordering::Relaxed), count);
    }

    #[test]
    fn unresolved_operator_failures_are_returned_to_python() {
        let workflow = Workflow::<Id>::build(|workflow| {
            let input = workflow.input::<u64>();
            let output = input.map(|_: &u64| -> anyhow::Result<u64> {
                anyhow::bail!("broken callback")
            });
            workflow.output(&output);
        });
        let mut runner = workflow.runner().unwrap();
        let input = runner.input::<u64>().unwrap();
        let mut revision = input.begin().unwrap();
        revision.insert(std::iter::empty().collect(), 1).unwrap();
        let _input = revision.seal().unwrap();
        let _run = runner.settle().unwrap();

        assert_eq!(runner.errors().len(), 1);
        assert_eq!(unresolved_failures(&runner), ["broken callback"]);
    }

    #[test]
    fn clear_dir_removes_non_hidden_file() {
        let dir = tempdir().unwrap();
        let file = dir.path().join("file.txt");

        fs::write(&file, "hello").unwrap();

        clear_dir(dir.path()).unwrap();

        assert!(!file.exists());
        assert!(dir.path().exists());
    }

    #[test]
    fn clear_dir_removes_non_hidden_directory_recursively() {
        let dir = tempdir().unwrap();
        let subdir = dir.path().join("subdir");

        fs::create_dir(&subdir).unwrap();
        fs::write(subdir.join("nested.txt"), "hello").unwrap();

        clear_dir(dir.path()).unwrap();

        assert!(!subdir.exists());
        assert!(dir.path().exists());
    }

    #[test]
    fn clear_dir_preserves_hidden_file() {
        let dir = tempdir().unwrap();
        let hidden = dir.path().join(".gitkeep");

        fs::write(&hidden, "").unwrap();

        clear_dir(dir.path()).unwrap();

        assert!(hidden.exists());
    }

    #[test]
    fn clear_dir_preserves_hidden_directory() {
        let dir = tempdir().unwrap();
        let hidden_dir = dir.path().join(".cache");

        fs::create_dir(&hidden_dir).unwrap();
        fs::write(hidden_dir.join("file.txt"), "hello").unwrap();

        clear_dir(dir.path()).unwrap();

        assert!(hidden_dir.exists());
        assert!(hidden_dir.join("file.txt").exists());
    }

    #[test]
    fn clear_dir_removes_only_non_hidden_entries() {
        let dir = tempdir().unwrap();

        let file = dir.path().join("file.txt");
        let subdir = dir.path().join("subdir");
        let hidden_file = dir.path().join(".gitkeep");
        let hidden_dir = dir.path().join(".cache");

        fs::write(&file, "hello").unwrap();

        fs::create_dir(&subdir).unwrap();
        fs::write(subdir.join("nested.txt"), "hello").unwrap();

        fs::write(&hidden_file, "").unwrap();

        fs::create_dir(&hidden_dir).unwrap();
        fs::write(hidden_dir.join("nested.txt"), "hello").unwrap();

        clear_dir(dir.path()).unwrap();

        assert!(!file.exists());
        assert!(!subdir.exists());

        assert!(hidden_file.exists());
        assert!(hidden_dir.exists());
        assert!(hidden_dir.join("nested.txt").exists());

        assert!(dir.path().exists());
    }

    #[test]
    fn clear_dir_empty_directory_is_ok() {
        let dir = tempdir().unwrap();

        clear_dir(dir.path()).unwrap();

        assert!(dir.path().exists());
    }
}
