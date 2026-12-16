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

//! Preview server.

use crossbeam::channel::{unbounded, Receiver};
use mio::Waker;
use pyo3::FromPyObject;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::{fs, thread};

use zensical_serve::handler::Stack;
use zensical_serve::middleware;
use zensical_serve::server::{Result, Server};

use super::config::Config;

mod client;

use client::Client;

// ----------------------------------------------------------------------------
// Structs
// ----------------------------------------------------------------------------

/// A preview server that stops and joins its thread when dropped.
pub struct PreviewServer {
    /// Waker for the server polling loop.
    waker: Arc<Waker>,
    /// Whether the server should shut down.
    shutdown: Arc<AtomicBool>,
    /// Server thread.
    thread: Option<thread::JoinHandle<Result>>,
}

/// Serve options.
#[derive(Clone, Debug, FromPyObject, PartialEq, Eq)]
#[pyo3(from_item_all)]
pub struct ServeOptions {
    /// Address to bind to.
    pub dev_addr: Option<String>,
    /// Browser origins permitted through reverse proxies.
    pub external_origins: Vec<String>,
    /// Whether to open the browser automatically.
    pub open: bool,
}

// ----------------------------------------------------------------------------
// Implementations
// ----------------------------------------------------------------------------

impl PreviewServer {
    /// Returns a waker for reload notifications.
    pub fn waker(&self) -> Arc<Waker> {
        self.waker.clone()
    }
}

impl Drop for PreviewServer {
    fn drop(&mut self) {
        // Request shutdown before waking the polling loop, then wait for the
        // listener to be released before another run binds the same address.
        self.shutdown.store(true, Ordering::Release);
        let _ = self.waker.wake();
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

// ----------------------------------------------------------------------------
// Functions
// ----------------------------------------------------------------------------

/// Creates a preview server and returns its advertised addresses.
pub fn create_server(
    config: &Config, receiver: Receiver<String>, options: ServeOptions,
) -> (PreviewServer, Vec<String>) {
    let site_dir = config.output_root().as_path().to_owned();
    fs::create_dir_all(&site_dir).expect("site directory could not be created");

    // The waker and bound addresses are returned through a one shot channel.
    // The waker is used when new events are emitted by the file watcher.
    let (tx, rx) = unbounded();
    let addr = options
        .dev_addr
        .unwrap_or_else(|| config.project.dev_addr.clone());
    let trusted_hosts = if options.external_origins.is_empty() {
        middleware::TrustedHosts::new(&addr)
    } else {
        match middleware::TrustedHosts::with_external_origins(
            &addr,
            &options.external_origins,
        ) {
            Ok(trusted) => trusted,
            Err(error) => {
                eprintln!("Error: {error}");
                std::process::exit(1);
            }
        }
    };
    // Create new thread to run the server
    let base = config.get_base_path();
    let shutdown = Arc::new(AtomicBool::new(false));
    let thread = thread::spawn({
        let tx = tx.clone();
        let shutdown = shutdown.clone();
        move || -> Result {
            // Ensure site directory exists
            fs::create_dir_all(&site_dir).unwrap();
            let stack = Stack::new()
                .with(trusted_hosts)
                .with(Client::default())
                .with(middleware::WebSocketHandshake::default())
                .with(middleware::NormalizePath::default())
                .with(middleware::BasePath::new(base).expect("invariant"))
                .with(
                    middleware::StaticFiles::new(&site_dir).expect("invariant"),
                );

            // Listener addresses are obtained after the server has been bound.
            let (mut server, addrs) =
                match Server::new(stack, &addr).and_then(|server| {
                    server.local_addrs().map(|addrs| (server, addrs))
                }) {
                    Ok(server) => server,
                    Err(err) => {
                        let _ = tx.send(Err(err));
                        return Ok(());
                    }
                };

            // Concrete addresses are used for ephemeral ports so that each URL
            // reaches the correct listener, even across address families.
            // Configured hostnames are preserved for explicit ports.
            let addrs = if addr
                .rsplit_once(':')
                .is_some_and(|(_, port)| port.parse::<u16>() == Ok(0))
            {
                addrs.iter().map(ToString::to_string).collect()
            } else {
                vec![addr]
            };

            // The first advertised address is opened when requested.
            if options.open {
                let url = format!("http://{}", addrs[0]);
                let _ = webbrowser::open(&url);
            }

            // The waker and advertised addresses are sent to the main thread.
            let _ = tx.send(Ok((server.waker(), addrs)));
            while !shutdown.load(Ordering::Acquire) {
                server.poll(Some(&receiver))?;
            }
            Ok(())
        }
    });

    // Server details are returned after successful binding, or the error is
    // reported if the server thread could not be started.
    match rx.recv().expect("invariant") {
        Ok((waker, addrs)) => (
            PreviewServer {
                waker,
                shutdown,
                thread: Some(thread),
            },
            addrs,
        ),
        Err(err) => {
            eprintln!("Error: {err}");
            std::process::exit(1);
        }
    }
}
