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

//! File agent.

use crossbeam::channel::{unbounded, Sender};
use std::path::{Path, PathBuf};
use std::thread::{Builder, JoinHandle};
use std::time::Duration;
use std::{fmt, fs};

mod error;
pub mod event;
mod handler;
mod manager;
mod monitor;

pub use error::{Error, Result};
pub use event::Event;
pub use handler::Handler;
pub use manager::Manager;
pub use monitor::{Kind, Monitor};

// ----------------------------------------------------------------------------
// Enums
// ----------------------------------------------------------------------------

/// File agent action.
#[derive(Debug)]
pub enum Action {
    /// Watch path.
    Watch(PathBuf),
    /// Unwatch path.
    Unwatch(PathBuf),
    /// Pending paths are scanned before the agent is finished.
    Finish,
}

// ----------------------------------------------------------------------------
// Structs
// ----------------------------------------------------------------------------

/// File agent.
pub struct Agent {
    /// Debounce timeout.
    timeout: Duration,
    /// Action sender.
    sender: Sender<Action>,
    /// Join handle for the agent thread.
    thread: Option<JoinHandle<Result>>,
}

// ----------------------------------------------------------------------------
// Implementations
// ----------------------------------------------------------------------------

impl Agent {
    /// A file agent is created.
    ///
    /// # Errors
    ///
    /// Watcher initialization and thread creation errors are returned.
    pub fn new<F>(timeout: Duration, mode: bool, f: F) -> Result<Self>
    where
        F: FnMut(Vec<Result<Event>>) -> Result + Send + 'static,
    {
        Self::with_manager(timeout, mode, Manager::new(), f)
    }

    /// A file agent is created with the supplied discovery settings.
    ///
    /// # Errors
    ///
    /// Watcher initialization and thread creation errors are returned.
    pub fn with_manager<F>(
        timeout: Duration, mode: bool, manager: Manager, f: F,
    ) -> Result<Self>
    where
        F: FnMut(Vec<Result<Event>>) -> Result + Send + 'static,
    {
        let (sender, receiver) = unbounded();
        // Build discovery is performed without operating-system watches, so
        // shared watcher limits cannot prevent a one-shot build.
        let monitor = if mode {
            Monitor::recommended()?
        } else {
            Monitor::new::<notify::NullWatcher>(notify::Config::default())?
        };
        let h = move || -> Result<()> {
            let mut handler = Handler::builder()
                .receiver(receiver)
                .handler(f)
                .monitor(monitor)
                .manager(manager)
                .build()?;

            // Start event loop, which will automatically exit when the file
            // agent is dropped, since the sender disconnects the receiver
            loop {
                if handler.handle(timeout)? {
                    return Ok(());
                }
            }
        };

        let thread =
            Builder::new().name(String::from("zrx/monitor")).spawn(h)?;

        // Return file agent
        Ok(Self {
            timeout,
            sender,
            thread: Some(thread),
        })
    }

    /// Watches the given path.
    ///
    /// This method submits an [`Action`] to watch the given path, which is
    /// processed in the next iteration of the agent's event loop.
    ///
    /// # Errors
    ///
    /// If action submission fails, [`Error::Disconnected`] is returned. This
    /// can practically never happen, as the channel is dropped on shutdown.
    /// Other than that, the given path must exist and be accessible, as it is
    /// canonicalized before being processed.
    ///
    /// # Examples
    ///
    /// ```
    /// # use std::error::Error;
    /// # fn main() -> Result<(), Box<dyn Error>> {
    /// use std::time::Duration;
    /// use zensical_watch::Agent;
    ///
    /// // Create file agent and start watching
    /// let agent = Agent::new(Duration::from_millis(20), false, |event| {
    ///     println!("Event: {:?}", event);
    ///     Ok(())
    /// })?;
    /// agent.watch(".")?;
    /// # Ok(())
    /// # }
    /// ```
    pub fn watch<P>(&self, path: P) -> Result
    where
        P: AsRef<Path>,
    {
        self.sender
            .send(Action::Watch(fs::canonicalize(path)?))
            .map_err(Into::into)
    }

    /// Unwatches the given path.
    ///
    /// This method submits an [`Action`] to unwatch the given path, which is
    /// processed in the next iteration of the file agent's event loop.
    ///
    /// # Errors
    ///
    /// If action submission fails, [`Error::Disconnected`] is returned. This
    /// can practically never happen, as the channel is dropped on shutdown.
    /// Other than that, the given path must exist and be accessible, as it is
    /// canonicalized before being processed.
    ///
    /// # Examples
    ///
    /// ```
    /// # use std::error::Error;
    /// # fn main() -> Result<(), Box<dyn Error>> {
    /// use std::time::Duration;
    /// use zensical_watch::Agent;
    ///
    /// // Create file agent and start watching
    /// let agent = Agent::new(Duration::from_millis(20), false, |event| {
    ///     println!("Event: {:?}", event);
    ///     Ok(())
    /// })?;
    /// agent.watch(".")?;
    ///
    /// // Stop watching
    /// agent.unwatch(".")?;
    /// # Ok(())
    /// # }
    /// ```
    pub fn unwatch<P>(&self, path: P) -> Result
    where
        P: AsRef<Path>,
    {
        self.sender
            .send(Action::Unwatch(fs::canonicalize(path)?))
            .map_err(Into::into)
    }

    /// Checks whether the agent thread has terminated.
    #[must_use]
    pub fn is_terminated(&self) -> bool {
        self.thread.as_ref().is_none_or(JoinHandle::is_finished)
    }

    /// Pending paths are scanned before the agent is finished.
    ///
    /// # Errors
    ///
    /// [`Error::Disconnected`] is returned if the agent has terminated.
    pub fn finish(&self) -> Result {
        self.sender.send(Action::Finish).map_err(Into::into)
    }

    /// The agent is joined and its terminal result is returned.
    ///
    /// # Errors
    ///
    /// Agent failures and thread panics are returned.
    pub fn join(&mut self) -> Result {
        self.thread.take().map_or(Ok(()), |thread| {
            thread.join().unwrap_or(Err(Error::Panicked))
        })
    }
}

// ----------------------------------------------------------------------------
// Trait implementations
// ----------------------------------------------------------------------------

impl fmt::Debug for Agent {
    /// Formats the file agent for debugging.
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.debug_struct("Agent")
            .field("timeout", &self.timeout)
            .field("pending", &self.sender.len())
            .finish_non_exhaustive()
    }
}

// ----------------------------------------------------------------------------
// Tests
// ----------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use crossbeam::channel::unbounded;
    use std::{fs, io};
    use tempfile::tempdir;

    use super::{Agent, Duration, Error};

    #[test]
    fn finish_scans_pending_paths_including_empty_directories() {
        let directory = tempdir().unwrap();
        let page = directory.path().join("index.md");
        let empty = directory.path().join("empty");
        fs::write(&page, "# Page").unwrap();
        fs::create_dir(&empty).unwrap();
        let page = fs::canonicalize(page).unwrap();
        let empty = fs::canonicalize(empty).unwrap();
        let (sender, receiver) = unbounded();

        // A long debounce interval is used so pending paths are flushed by finish.
        let mut agent =
            Agent::new(Duration::from_secs(60), false, move |events| {
                sender.send(events).unwrap();
                Ok(())
            })
            .unwrap();
        agent.watch(&page).unwrap();
        agent.watch(&empty).unwrap();
        agent.finish().unwrap();

        let events = receiver.recv_timeout(Duration::from_secs(5)).unwrap();
        agent.join().unwrap();

        // Both roots must be discovered before successful completion is reported.
        let paths = events
            .into_iter()
            .map(|event| event.unwrap().path().as_ref().clone())
            .collect::<Vec<_>>();
        assert_eq!(paths, vec![page, empty]);
        assert!(agent.is_terminated());
    }

    #[test]
    fn paths_can_be_registered_after_an_idle_scan() {
        let directory = tempdir().unwrap();
        let first = directory.path().join("first.md");
        let second = directory.path().join("second.md");
        fs::write(&first, "# First").unwrap();
        fs::write(&second, "# Second").unwrap();
        let first = fs::canonicalize(first).unwrap();
        let second = fs::canonicalize(second).unwrap();
        let (sender, receiver) = unbounded();
        let mut agent =
            Agent::new(Duration::from_millis(1), false, move |events| {
                sender.send(events).unwrap();
                Ok(())
            })
            .unwrap();

        agent.watch(&first).unwrap();
        let initial = receiver.recv_timeout(Duration::from_secs(5)).unwrap();
        assert_eq!(initial[0].as_ref().unwrap().path().as_ref(), &first);

        // A pause beyond the former idle timeout must not finish discovery.
        assert!(receiver.recv_timeout(Duration::from_millis(150)).is_err());
        assert!(!agent.is_terminated());

        agent.watch(&second).unwrap();
        agent.finish().unwrap();
        let remaining = receiver.recv_timeout(Duration::from_secs(5)).unwrap();
        agent.join().unwrap();

        assert_eq!(remaining[0].as_ref().unwrap().path().as_ref(), &second);
    }

    #[test]
    fn callback_failure_is_preserved_when_agent_is_joined() {
        let directory = tempdir().unwrap();
        let page = directory.path().join("index.md");
        fs::write(&page, "# Page").unwrap();
        let mut agent = Agent::new(Duration::from_secs(60), false, |_| {
            Err(io::Error::other("discovery callback failed").into())
        })
        .unwrap();
        agent.watch(&page).unwrap();
        agent.finish().unwrap();

        let error = agent.join().unwrap_err();

        assert_eq!(error.to_string(), "discovery callback failed");
    }

    #[test]
    fn callback_panic_is_reported_as_agent_failure() {
        let directory = tempdir().unwrap();
        let page = directory.path().join("index.md");
        fs::write(&page, "# Page").unwrap();
        let mut agent = Agent::new(Duration::from_secs(60), false, |_| {
            panic!("discovery callback panicked");
        })
        .unwrap();
        agent.watch(&page).unwrap();
        agent.finish().unwrap();

        let error = agent.join().unwrap_err();

        assert!(matches!(error, Error::Panicked));
    }
}
