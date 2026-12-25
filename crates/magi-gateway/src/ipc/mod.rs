//! IPC subsystem — NDJSON channel between Rust gateway and Python worker.

pub mod client;
pub mod connection;
pub mod protocol;

/// Only explicitly listed POSTs may be cancelled and retain the long scan budget.
pub(crate) fn is_long_read_post_path(path: &str) -> bool {
    crate::GATEWAY_ROUTES["cancellable_read_posts"]
        .as_array()
        .expect("cancellable read POST paths")
        .iter()
        .any(|entry| entry.as_str() == Some(path))
}

pub use client::IpcClient;
pub use connection::RuntimeConnection;
