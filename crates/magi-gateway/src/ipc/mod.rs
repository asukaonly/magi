//! IPC subsystem — NDJSON channel between Rust gateway and Python worker.

pub mod client;
pub mod connection;
pub mod protocol;

/// Read-only POST whose history scan can outlive the short interactive deadline.
pub(crate) const DISCOVERY_PATH: &str = "/api/timeline/discover";

pub use client::IpcClient;
pub use connection::RuntimeConnection;
