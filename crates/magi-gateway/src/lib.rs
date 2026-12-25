static GATEWAY_ROUTES: std::sync::LazyLock<serde_json::Value> = std::sync::LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../contracts/api/gateway_routes.json"))
        .expect("gateway route manifest")
});

pub mod api;
pub mod auth;
pub mod client_events;
pub mod db;
pub mod ipc;
pub mod notification_bridge;

// Re-export axum for consumers that need to start the server
pub use axum;

pub mod events;

pub mod database_gate;

pub mod maintenance;

pub mod push;
