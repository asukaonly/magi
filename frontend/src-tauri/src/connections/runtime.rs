//! Desktop connection lifecycle and native commands; service implementation lives in the server.

use super::{
    offline::OfflineConnection,
    protocol::{CenterClient, CenterError},
    Profile,
};
use crate::startup_diagnostics::{StartupAttempt, StartupReport};
use crate::{connections, service_host};
use magi_service_contract::config::ServerConfig;
use serde::Serialize;
#[cfg(test)]
use std::fs;
use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use tauri::{AppHandle, Manager, State};

mod recovery;
pub use recovery::start_monitor;

#[derive(Default)]
pub struct ConnectionRuntime {
    generation: AtomicU64,
    shutting_down: AtomicBool,
    active: Mutex<Option<ActiveConnection>>,
    pub(crate) operation: tokio::sync::Mutex<()>,
    startup: Mutex<Option<Arc<StartupAttempt>>>,
    offline_attempt: Mutex<Option<(u64, Profile)>>,
    offline_revision: AtomicU64,
}

struct ActiveConnection {
    service: Option<service_host::LocalService>,
    response: ConnectionInfo,
    recovery: recovery::RecoverySchedule,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ConnectionInfo {
    pub(crate) connection_generation: u64,
    pub(crate) ok: bool,
    pub(crate) base_url: String,
    pub(crate) session_token: String,
    pub(crate) server_id: String,
    pub(crate) profile_id: String,
    pub(crate) mode: String,
    pub(crate) data_epoch: String,
    pub(crate) content_epoch: String,
    pub(crate) expires_at_ms: Option<i64>,
    pub(crate) local_service_pid: Option<u32>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PollStartupResponse {
    connection_generation: u64,
    ready: bool,
    phase: String,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ConnectionSnapshot {
    generation: u64,
    profile_id: String,
    mode: String,
    recovering: bool,
}

/// A credential-free snapshot, readable even while connection operations wait.
#[tauri::command]
pub fn read_connection_snapshot(
    state: State<'_, ConnectionRuntime>,
) -> Result<Option<ConnectionSnapshot>, String> {
    state.connection_snapshot()
}

impl ConnectionRuntime {
    fn connection_snapshot(&self) -> Result<Option<ConnectionSnapshot>, String> {
        let active = self
            .active
            .lock()
            .map_err(|_| "Connection state unavailable")?;
        Ok(active.as_ref().map(|active| ConnectionSnapshot {
            generation: self.generation.load(Ordering::Acquire),
            profile_id: active.response.profile_id.clone(),
            mode: active.response.mode.clone(),
            recovering: active.response.mode == "local" && active.service.is_none(),
        }))
    }
    pub fn shutdown(&self) -> Result<(), String> {
        self.shutting_down.store(true, Ordering::Release);
        self.disconnect()
    }

    pub fn snapshot(&self) -> Result<(u64, ConnectionInfo), String> {
        let active = self
            .active
            .lock()
            .map_err(|_| "Connection state unavailable")?;
        let info = active
            .as_ref()
            .ok_or("Connect to a center first")?
            .response
            .clone();
        Ok((self.generation.load(Ordering::Acquire), info))
    }

    pub fn is_current(&self, generation: u64) -> bool {
        self.generation.load(Ordering::Acquire) == generation
    }

    /// Invalidate client work before releasing the owned local service, if any.
    pub fn disconnect(&self) -> Result<(), String> {
        self.offline_revision.fetch_add(1, Ordering::AcqRel);
        *self
            .offline_attempt
            .lock()
            .map_err(|_| "Offline state unavailable")? = None;
        let previous = {
            let mut active = self
                .active
                .lock()
                .map_err(|_| "Connection state unavailable")?;
            self.generation.fetch_add(1, Ordering::AcqRel);
            if let Some(active) = active.as_ref() {
                active.recovery.cancelled.store(true, Ordering::Release);
            }
            active.take()
        };
        // Dropping a local service closes its owner pipe and waits for its children.
        // A remote connection owns no service process and needs no shutdown request.
        drop(previous);
        Ok(())
    }
}

async fn reuse_local_connection(
    state: &ConnectionRuntime,
    connections: &connections::Connections,
    profile_id: &str,
    attempt: Arc<StartupAttempt>,
) -> Result<Option<ConnectionInfo>, CenterError> {
    let generation = state.generation.load(Ordering::Acquire);
    let snapshot = {
        let mut runtime = state
            .active
            .lock()
            .map_err(|_| "Service state lock failed")?;
        let Some(active) = runtime.as_mut() else {
            return Ok(None);
        };
        if active.response.mode != "local" || active.response.profile_id != profile_id {
            return Ok(None);
        }
        let Some(service) = active.service.as_mut() else {
            return Err("Local service recovery is in progress".into());
        };
        if !service.running()? {
            return Ok(None);
        }
        service.observe_startup(attempt);
        active.response.clone()
    };
    let info = CenterClient::local(&snapshot.base_url)?
        .info(&snapshot.session_token)
        .await?;
    if info.server_id != snapshot.server_id {
        return Err("Center identity changed".into());
    }
    connections
        .observe_offline_info(&connections.profile(profile_id)?, &info)
        .await?;
    let mut response = snapshot;
    response.data_epoch = info.maintenance.data_epoch;
    response.content_epoch = info.maintenance.content_epoch;
    let mut runtime = state
        .active
        .lock()
        .map_err(|_| "Service state lock failed")?;
    let active = runtime.as_mut().ok_or("Local service disconnected")?;
    if !state.is_current(generation) || active.response.profile_id != profile_id {
        return Err("Connection changed".into());
    }
    active.response = response.clone();
    Ok(Some(response))
}

#[tauri::command]
pub async fn connect_active_profile(
    app: AppHandle,
    state: State<'_, ConnectionRuntime>,
    connections: State<'_, connections::Connections>,
) -> Result<ConnectionInfo, String> {
    let attempt = Arc::new(StartupAttempt::new(None));
    let result = connect_profile(app, &state, &connections, attempt.clone()).await;
    if let Err(error) = &result {
        attempt.fail(error);
    }
    result
}

async fn connect_profile(
    app: AppHandle,
    state: &ConnectionRuntime,
    connections: &connections::Connections,
    attempt: Arc<StartupAttempt>,
) -> Result<ConnectionInfo, String> {
    let _operation = state.operation.lock().await;
    *state.startup.lock().unwrap_or_else(|e| e.into_inner()) = Some(attempt.clone());
    if state.shutting_down.load(Ordering::Acquire) {
        return Err("Desktop is stopping".into());
    }
    connections.require_available()?;
    let profile_id = connections
        .list()
        .active_profile_id
        .ok_or("Select a connection first")?;
    *state
        .offline_attempt
        .lock()
        .map_err(|_| "Offline state unavailable")? = None;
    let expected = connections.profile(&profile_id)?;
    attempt.mode(if matches!(expected, Profile::Local { .. }) {
        "local"
    } else {
        "remote"
    });
    let previous_generation = state.generation.load(Ordering::Acquire);
    drop(_operation);
    if let Some(response) = inspect_connection_result(
        &state,
        &connections,
        &expected,
        previous_generation,
        reuse_local_connection(state, connections, &profile_id, attempt.clone()).await,
    )
    .await?
    {
        attempt.phase("waiting_for_worker");
        return Ok(response);
    }
    let operation = state.operation.lock().await;
    if !state.is_current(previous_generation)
        || connections.list().active_profile_id.as_deref() != Some(&profile_id)
    {
        return Err("Connection changed during startup".into());
    }
    state.disconnect()?;
    let generation = state.generation.load(Ordering::Acquire);
    let profile = connections.profile(&profile_id)?;
    drop(operation);
    let (service, base_url, token, expiry, mode, expected_id) = match profile {
        Profile::Local { .. } => {
            attempt.phase("preparing_service");
            let data = service_host::local_data_root()?;
            let (binary, mut config) = if cfg!(debug_assertions) {
                let project = Path::new(env!("CARGO_MANIFEST_DIR"))
                    .parent()
                    .and_then(Path::parent)
                    .ok_or("Project directory is unavailable")?;
                (
                    project.join(if cfg!(windows) {
                        "target/debug/magi-server.exe"
                    } else {
                        "target/debug/magi-server"
                    }),
                    ServerConfig::for_development(project, data),
                )
            } else {
                let bundle = app
                    .path()
                    .resource_dir()
                    .map_err(|e| e.to_string())?
                    .join("server-dist");
                (
                    bundle.join(if cfg!(windows) {
                        "magi-server.exe"
                    } else {
                        "magi-server"
                    }),
                    ServerConfig::for_bundle(&bundle, data),
                )
            };
            config.port = 0;
            let config_path = app
                .path()
                .app_config_dir()
                .map_err(|e| e.to_string())?
                .join("local-server.json");
            let log_path = app
                .path()
                .app_log_dir()
                .map_err(|e| e.to_string())?
                .join("service.log");
            let launch_attempt = attempt.clone();
            let service = tokio::task::spawn_blocking(move || {
                service_host::LocalService::start(
                    &binary,
                    &config,
                    &config_path,
                    log_path,
                    launch_attempt,
                )
            })
            .await
            .map_err(|_| "Service launch failed")??;
            let base = service.base_url.clone();
            let token = service.session_token.clone();
            (Some(service), base, token, None, "local", None)
        }
        Profile::Remote {
            api_base_url,
            server_id,
            ..
        } => {
            attempt.phase("authenticating");
            let session = inspect_connection_result(
                &state,
                &connections,
                &expected,
                generation,
                connections.renew(profile_id.clone()).await,
            )
            .await?;
            (
                None,
                api_base_url,
                session.access_token,
                Some(session.expires_at_ms),
                "remote",
                Some(server_id),
            )
        }
    };
    attempt.phase("connecting");
    let client = if mode == "local" {
        CenterClient::local(&base_url)?
    } else {
        CenterClient::remote(&base_url)?
    };
    let info = inspect_connection_result(
        &state,
        &connections,
        &expected,
        generation,
        client.info(&token).await,
    )
    .await?;
    if expected_id.as_ref().is_some_and(|id| *id != info.server_id) {
        connections
            .invalidate_offline_for_profile(&expected)
            .await?;
        return Err("Center identity changed".into());
    }
    connections.observe_offline_info(&expected, &info).await?;
    let response = ConnectionInfo {
        connection_generation: generation,
        ok: true,
        base_url,
        session_token: token,
        server_id: info.server_id,
        profile_id,
        mode: mode.into(),
        data_epoch: info.maintenance.data_epoch,
        content_epoch: info.maintenance.content_epoch,
        expires_at_ms: expiry,
        local_service_pid: service.as_ref().map(service_host::LocalService::pid),
    };
    let _operation = state.operation.lock().await;
    if !state.is_current(generation)
        || connections.list().active_profile_id.as_deref() != Some(&response.profile_id)
    {
        return Err("Connection changed during startup".into());
    }
    let mut active = state
        .active
        .lock()
        .map_err(|_| "Service state lock failed")?;
    if state.shutting_down.load(Ordering::Acquire) {
        return Err("Desktop is stopping".into());
    }
    *active = Some(ActiveConnection {
        service,
        response: response.clone(),
        recovery: Default::default(),
    });
    attempt.phase("waiting_for_worker");
    Ok(response)
}

#[tauri::command]
pub async fn poll_connection_startup(
    state: State<'_, ConnectionRuntime>,
    connections: State<'_, connections::Connections>,
) -> Result<PollStartupResponse, String> {
    poll_startup(&state, &connections).await
}

async fn poll_startup(
    state: &ConnectionRuntime,
    connections: &connections::Connections,
) -> Result<PollStartupResponse, String> {
    let attempt = state
        .startup
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    let result = poll_startup_inner(state, connections).await;
    if let Some(attempt) = attempt {
        match &result {
            Ok(response) => attempt.phase(&response.phase),
            Err(error) => attempt.fail(error),
        }
    }
    result
}

async fn poll_startup_inner(
    state: &ConnectionRuntime,
    connections: &connections::Connections,
) -> Result<PollStartupResponse, String> {
    let _operation = state.operation.lock().await;
    let response = {
        let mut runtime = state
            .active
            .lock()
            .map_err(|_| "Service state lock failed")?;
        let active = runtime.as_mut().ok_or("Service is not connected")?;
        if let Some(service) = active.service.as_mut() {
            if !service.running()? {
                return Err("Local service exited; inspect startup diagnostics".into());
            }
        }
        active.response.clone()
    };
    drop(_operation);
    let client = if response.mode == "local" {
        CenterClient::local(&response.base_url)?
    } else {
        CenterClient::remote(&response.base_url)?
    };
    let expected = connections.profile(&response.profile_id)?;
    let info = inspect_connection_result(
        &state,
        &connections,
        &expected,
        response.connection_generation,
        client.info(&response.session_token).await,
    )
    .await?;
    if !state.is_current(response.connection_generation) {
        return Ok(PollStartupResponse {
            ready: false,
            phase: "connecting".into(),
            connection_generation: state.generation.load(Ordering::Acquire),
        });
    }
    if info.server_id != response.server_id {
        connections
            .invalidate_offline_for_profile(&expected)
            .await?;
        return Err("Center identity changed".into());
    }
    connections.observe_offline_info(&expected, &info).await?;
    let maintenance = !matches!(info.maintenance.phase.as_str(), "idle" | "completed");
    Ok(PollStartupResponse {
        connection_generation: response.connection_generation,
        ready: info.service_ready || maintenance,
        phase: if maintenance {
            "recovering_maintenance"
        } else if info.service_ready {
            "ready"
        } else {
            "waiting_for_worker"
        }
        .into(),
    })
}

async fn inspect_connection_result<T>(
    state: &ConnectionRuntime,
    connections: &connections::Connections,
    expected: &Profile,
    generation: u64,
    result: Result<T, CenterError>,
) -> Result<T, String> {
    let _operation = state.operation.lock().await;
    if state.is_current(generation)
        && connections.list().active_profile_id.as_deref() == Some(expected.id())
        && connections.profile(expected.id()).as_ref() == Ok(expected)
    {
        *state
            .offline_attempt
            .lock()
            .map_err(|_| "Offline state unavailable")? = result
            .as_ref()
            .err()
            .filter(|error| error.permits_offline())
            .map(|_| (generation, expected.clone()));
        if result.as_ref().is_err_and(|error| !error.permits_offline()) {
            state.offline_revision.fetch_add(1, Ordering::AcqRel);
            connections.invalidate_offline_for_profile(expected).await?;
        }
    }
    result.map_err(String::from)
}

#[tauri::command]
pub async fn read_offline_connection(
    state: State<'_, ConnectionRuntime>,
    connections: State<'_, connections::Connections>,
) -> Result<Option<OfflineConnection>, String> {
    read_offline(&state, &connections).await
}

async fn read_offline(
    state: &ConnectionRuntime,
    connections: &connections::Connections,
) -> Result<Option<OfflineConnection>, String> {
    let _operation = state.operation.lock().await;
    let attempt = state
        .offline_attempt
        .lock()
        .map_err(|_| "Offline state unavailable")?
        .clone();
    let Some((generation, expected)) = attempt else {
        return Ok(None);
    };
    if !state.is_current(generation)
        || connections.list().active_profile_id.as_deref() != Some(expected.id())
        || connections.profile(expected.id()).as_ref() != Ok(&expected)
    {
        return Ok(None);
    }
    connections.offline_descriptor(expected).await
}

#[tauri::command]
pub async fn invalidate_offline_connection(
    state: State<'_, ConnectionRuntime>,
    connections: State<'_, connections::Connections>,
    connection_generation: u64,
) -> Result<(), String> {
    invalidate_offline(&state, &connections, connection_generation).await
}

async fn invalidate_offline(
    state: &ConnectionRuntime,
    connections: &connections::Connections,
    connection_generation: u64,
) -> Result<(), String> {
    let _operation = state.operation.lock().await;
    if !state.is_current(connection_generation) {
        return Err("Connection changed".into());
    }
    state.offline_revision.fetch_add(1, Ordering::AcqRel);
    *state
        .offline_attempt
        .lock()
        .map_err(|_| "Offline state unavailable")? = None;
    let id = connections
        .list()
        .active_profile_id
        .ok_or("Select a connection first")?;
    connections
        .invalidate_offline_for_profile(&connections.profile(&id)?)
        .await
}

#[tauri::command]
pub async fn confirm_offline_connection(
    state: State<'_, ConnectionRuntime>,
    connections: State<'_, connections::Connections>,
    connection_generation: u64,
) -> Result<OfflineConnection, String> {
    confirm_offline(&state, &connections, connection_generation).await
}

async fn confirm_offline(
    state: &ConnectionRuntime,
    connections: &connections::Connections,
    generation: u64,
) -> Result<OfflineConnection, String> {
    let operation = state.operation.lock().await;
    let (owner, response) = state.snapshot()?;
    if generation != owner {
        return Err("Connection changed".into());
    }
    let revision = state.offline_revision.load(Ordering::Acquire);
    let storage_revision = connections.offline_revision();
    let expected = connections.profile(&response.profile_id)?;
    drop(operation);
    let client = if response.mode == "local" {
        CenterClient::local(&response.base_url)?
    } else {
        CenterClient::remote(&response.base_url)?
    };
    let info = inspect_connection_result(
        state,
        connections,
        &expected,
        generation,
        client.info(&response.session_token).await,
    )
    .await?;
    let _operation = state.operation.lock().await;
    if !state.is_current(generation)
        || connections.list().active_profile_id.as_deref() != Some(expected.id())
        || connections.profile(expected.id()).as_ref() != Ok(&expected)
    {
        return Err("Connection changed".into());
    }
    if state.offline_revision.load(Ordering::Acquire) != revision
        || connections.offline_revision() != storage_revision
    {
        return Err("Offline confirmation was invalidated".into());
    }
    *state
        .offline_attempt
        .lock()
        .map_err(|_| "Offline state unavailable")? = None;
    if info.server_id != response.server_id {
        connections
            .invalidate_offline_for_profile(&expected)
            .await?;
        return Err("Center identity changed".into());
    }
    if !info.service_ready || !matches!(info.maintenance.phase.as_str(), "idle" | "completed") {
        connections
            .invalidate_offline_for_profile(&expected)
            .await?;
        return Err("Center maintenance or startup is incomplete".into());
    }
    let descriptor = OfflineConnection {
        version: 1,
        profile_id: response.profile_id,
        mode: response.mode,
        server_id: info.server_id,
        data_epoch: info.maintenance.data_epoch,
        content_epoch: info.maintenance.content_epoch,
        verified_at_ms: std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_err(|_| "System clock is invalid")?
            .as_millis()
            .try_into()
            .map_err(|_| "System clock is invalid")?,
    };
    connections
        .record_offline(expected, descriptor.clone(), storage_revision)
        .await
        .map_err(|error| {
            if error == "Offline confirmation was invalidated"
                || error == "Connection changed during offline confirmation"
            {
                error
            } else {
                "offline_snapshot_unavailable".into()
            }
        })?;
    Ok(descriptor)
}

#[tauri::command]
pub async fn disconnect_service(
    state: State<'_, ConnectionRuntime>,
) -> Result<serde_json::Value, String> {
    let _operation = state.operation.lock().await;
    state.disconnect()?;
    Ok(serde_json::json!({"ok":true}))
}

#[tauri::command]
pub fn client_reset_pending(connections: State<'_, connections::Connections>) -> bool {
    connections.reset_pending()
}

#[tauri::command]
pub async fn reset_client_connections(
    state: State<'_, ConnectionRuntime>,
    connections: State<'_, connections::Connections>,
    delivery: State<'_, crate::background_delivery::DeliveryRuntime>,
    discard_pending: bool,
) -> Result<(), String> {
    if !discard_pending {
        return Err("Confirm discarding local drafts and pending deliveries first".into());
    }
    let _operation = state.operation.lock().await;
    connections.begin_reset().await?;
    state.disconnect()?;
    connections.clear_for_reset().await?;
    delivery.storage(|queue| queue.clear_all()).await?;
    connections.mark_reset_cleared()
}

#[tauri::command]
pub async fn complete_client_reset(
    state: State<'_, ConnectionRuntime>,
    connections: State<'_, connections::Connections>,
) -> Result<(), String> {
    let _operation = state.operation.lock().await;
    connections.complete_reset().await
}

#[tauri::command]
pub fn read_connection_startup_diagnostics(
    state: State<'_, ConnectionRuntime>,
) -> Option<StartupReport> {
    let attempt = state
        .startup
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    attempt.map(|attempt| attempt.report())
}

#[tauri::command]
pub fn list_connection_profiles(
    connections: State<'_, connections::Connections>,
) -> serde_json::Value {
    serde_json::json!({"state":connections.list(),"supports_remote":cfg!(any(unix, windows))})
}

#[tauri::command]
pub async fn pair_center(
    connections: State<'_, connections::Connections>,
    address: String,
    pairing_token: String,
    name: String,
    device_name: String,
) -> Result<Profile, String> {
    connections
        .pair(address, pairing_token, name, device_name)
        .await
}

#[tauri::command]
pub async fn select_connection_profile(
    connections: State<'_, connections::Connections>,
    state: State<'_, ConnectionRuntime>,
    profile_id: String,
) -> Result<(), String> {
    let _operation = state.operation.lock().await;
    connections.profile(&profile_id)?;
    state.disconnect()?;
    connections.activate(profile_id).await
}

#[tauri::command]
pub async fn forget_connection_profile(
    connections: State<'_, connections::Connections>,
    state: State<'_, ConnectionRuntime>,
    delivery: State<'_, crate::background_delivery::DeliveryRuntime>,
    profile_id: String,
    discard_pending: bool,
) -> Result<(), String> {
    let _operation = state.operation.lock().await;
    if profile_id == "local" {
        return Err("The local connection cannot be removed".into());
    }
    connections.profile(&profile_id)?;
    let queued_profile = profile_id.clone();
    let queue = delivery
        .storage(move |queue| queue.profile_status(&queued_profile))
        .await?;
    require_discard_confirmation(&queue, discard_pending)?;
    if connections.list().active_profile_id.as_deref() == Some(&profile_id) {
        state.disconnect()?;
    }
    let queue_profile = profile_id.clone();
    delivery
        .storage(move |queue| queue.forget(&queue_profile))
        .await?;
    connections.forget(profile_id).await
}

fn require_discard_confirmation(
    queue: &magi_delivery::QueueStatus,
    confirmed: bool,
) -> Result<(), String> {
    if queue.pending + queue.failed > 0 && !confirmed {
        return Err("connection_has_pending_data".into());
    }
    Ok(())
}

#[tauri::command]
pub async fn connection_profile_queue(
    connections: State<'_, connections::Connections>,
    delivery: State<'_, crate::background_delivery::DeliveryRuntime>,
    profile_id: String,
) -> Result<magi_delivery::QueueStatus, String> {
    connections.profile(&profile_id)?;
    delivery
        .storage(move |queue| queue.profile_status(&profile_id))
        .await
}

#[tauri::command]
pub async fn repair_connection_profile(
    connections: State<'_, connections::Connections>,
    state: State<'_, ConnectionRuntime>,
    delivery: State<'_, crate::background_delivery::DeliveryRuntime>,
    profile_id: String,
    address: String,
    name: String,
    pairing_token: Option<String>,
    device_name: String,
    discard_pending: bool,
) -> Result<Profile, String> {
    let generation = state.generation.load(Ordering::Acquire);
    let replaces_authorization = pairing_token.is_some();
    if replaces_authorization {
        let id = profile_id.clone();
        let queue = delivery
            .storage(move |queue| queue.profile_status(&id))
            .await?;
        require_discard_confirmation(&queue, discard_pending)?;
    }
    let repair = connections
        .prepare_repair(
            profile_id.clone(),
            address,
            name,
            pairing_token,
            device_name,
        )
        .await?;
    let _operation = state.operation.lock().await;
    if !state.is_current(generation) {
        return Err("Connection changed during repair".into());
    }
    if replaces_authorization {
        let id = profile_id.clone();
        let queue = delivery
            .storage(move |queue| queue.profile_status(&id))
            .await?;
        require_discard_confirmation(&queue, discard_pending)?;
    }
    connections.validate_repair(&repair)?;
    // A new authorization owns a different producer identity. Never silently replay
    // old records as that identity, even when both connect to the same center.
    if connections.list().active_profile_id.as_deref() == Some(&profile_id) {
        state.disconnect()?;
    }
    if replaces_authorization {
        let id = profile_id.clone();
        delivery.storage(move |queue| queue.forget(&id)).await?;
    }
    connections.apply_repair(repair).await
}

#[tauri::command]
pub async fn renew_center_session(
    connections: State<'_, connections::Connections>,
    state: State<'_, ConnectionRuntime>,
    profile_id: String,
) -> Result<connections::AccessSession, String> {
    renew_session(&connections, &state, profile_id).await
}

async fn renew_session(
    connections: &connections::Connections,
    state: &ConnectionRuntime,
    profile_id: String,
) -> Result<connections::AccessSession, String> {
    let _operation = state.operation.lock().await;
    if connections.list().active_profile_id.as_deref() != Some(&profile_id) {
        return Err("Connection is no longer active".into());
    }
    let generation = state.generation.load(Ordering::Acquire);
    drop(_operation);
    let session = connections.renew(profile_id.clone()).await?;
    let _operation = state.operation.lock().await;
    if !state.is_current(generation)
        || connections.list().active_profile_id.as_deref() != Some(&profile_id)
    {
        return Err("Connection changed during session renewal".into());
    }
    if let Some(active) = state
        .active
        .lock()
        .map_err(|_| "Service state lock failed")?
        .as_mut()
    {
        if active.response.profile_id != profile_id {
            return Err("Connection changed during session renewal".into());
        }
        active.response.session_token = session.access_token.clone();
        active.response.expires_at_ms = Some(session.expires_at_ms);
    }
    Ok(session)
}

#[cfg(test)]
mod tests;
