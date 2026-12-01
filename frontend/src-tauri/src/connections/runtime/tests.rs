use super::*;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

pub(super) fn connection_info(mode: &str) -> ConnectionInfo {
    ConnectionInfo {
        connection_generation: 0,
        ok: true,
        base_url: "https://remote.example/api".into(),
        session_token: "test-session".into(),
        server_id: "center".into(),
        profile_id: mode.into(),
        mode: mode.into(),
        data_epoch: "data".into(),
        content_epoch: "content".into(),
        expires_at_ms: Some(1),
        local_service_pid: None,
    }
}

fn offline_fixture(
    root: &Path,
    address: String,
) -> (
    connections::Connections,
    ConnectionRuntime,
    Profile,
    OfflineConnection,
) {
    let connections = connections::Connections::open(root).unwrap();
    let id = uuid::Uuid::new_v4().to_string();
    let server_id = uuid::Uuid::new_v4().to_string();
    let profile = Profile::Remote {
        id: id.clone(),
        name: "Center".into(),
        api_base_url: address.clone(),
        server_id: server_id.clone(),
        client_id: uuid::Uuid::new_v4().to_string(),
    };
    {
        let mut store = connections.store.lock().unwrap();
        let mut data = store.data.clone();
        data.profiles.push(profile.clone());
        data.active_profile_id = Some(id.clone());
        store.save(data).unwrap();
    }
    connections.credentials.put(&id, &"a".repeat(64)).unwrap();
    let state = ConnectionRuntime::default();
    let mut response = connection_info("remote");
    response.base_url = address;
    response.profile_id = id.clone();
    response.server_id = server_id.clone();
    *state.active.lock().unwrap() = Some(ActiveConnection {
        service: None,
        response,
        recovery: Default::default(),
    });
    let descriptor = OfflineConnection {
        version: 1,
        profile_id: id,
        mode: "remote".into(),
        server_id,
        data_epoch: "data".into(),
        content_epoch: "content".into(),
        verified_at_ms: 123,
    };
    (connections, state, profile, descriptor)
}

async fn closed_address() -> String {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    format!("http://{}/api", listener.local_addr().unwrap())
}

async fn network_error(address: &str) -> CenterError {
    CenterClient::remote(address)
        .unwrap()
        .info("test-access")
        .await
        .err()
        .unwrap()
}

fn info_body(server_id: &str, ready: bool, phase: &str) -> String {
    serde_json::json!({"success":true,"data":{"server_id":server_id,"protocol_version":magi_service_contract::SERVER_PROTOCOL_VERSION,
            "service_ready":ready,"maintenance":{"data_epoch":"data","content_epoch":"content","phase":phase}}}).to_string()
}

async fn send_info(listener: tokio::net::TcpListener, body: String) {
    let (mut socket, _) = listener.accept().await.unwrap();
    let mut request = [0; 4096];
    let length = socket.read(&mut request).await.unwrap();
    let headers = String::from_utf8_lossy(&request[..length]);
    assert!(headers.starts_with("GET /api/server/info "));
    assert!(headers.contains("x-magi-session-token: test-session"));
    socket
        .write_all(
            format!(
                "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                body.len()
            )
            .as_bytes(),
        )
        .await
        .unwrap();
}

#[tokio::test]
async fn failed_startup_poll_allows_only_current_profile_offline_without_locking_switch() {
    let root = tempfile::tempdir().unwrap();
    let address = closed_address().await;
    let (connections, state, profile, descriptor) = offline_fixture(root.path(), address.clone());
    connections
        .record_offline(
            profile.clone(),
            descriptor.clone(),
            connections.offline_revision(),
        )
        .await
        .unwrap();
    let attempt = Arc::new(StartupAttempt::new(Some("remote")));
    *state.startup.lock().unwrap() = Some(attempt.clone());
    assert!(read_offline(&state, &connections).await.unwrap().is_none());
    // Windows may retry refused loopback connections for more than two seconds.
    // Keep this test's deadline outside the client's 20-second request deadline.
    let error = tokio::time::timeout(
        std::time::Duration::from_secs(25),
        poll_startup(&state, &connections),
    )
    .await
    .unwrap()
    .err()
    .unwrap();
    assert_eq!(error, "center_network_unavailable");
    assert_eq!(
        attempt.report().failure_message.as_deref(),
        Some("center_network_unavailable")
    );
    assert!(attempt.report().failed_at_ms.is_some());
    assert!(attempt.report().log_path.is_none());
    assert_eq!(
        read_offline(&state, &connections).await.unwrap(),
        Some(descriptor.clone())
    );
    assert!(state
        .active
        .lock()
        .unwrap()
        .as_ref()
        .unwrap()
        .service
        .is_none());
    inspect_connection_result(&state, &connections, &profile, 0, Ok(()))
        .await
        .unwrap();
    assert!(read_offline(&state, &connections).await.unwrap().is_none());
    state.disconnect().unwrap();
    let error = network_error(&address).await;
    inspect_connection_result::<()>(&state, &connections, &profile, 0, Err(error))
        .await
        .unwrap_err();
    assert!(read_offline(&state, &connections).await.unwrap().is_none());
    *state.offline_attempt.lock().unwrap() = Some((1, profile.clone()));
    connections.activate("local".into()).await.unwrap();
    assert!(read_offline(&state, &connections).await.unwrap().is_none());
}

#[tokio::test]
async fn late_startup_poll_cannot_overwrite_a_new_attempt() {
    let root = tempfile::tempdir().unwrap();
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let (connections, state, _, _) = offline_fixture(
        root.path(),
        format!("http://{}/api", listener.local_addr().unwrap()),
    );
    let old = Arc::new(StartupAttempt::new(Some("remote")));
    *state.startup.lock().unwrap() = Some(old.clone());
    let replacement = Arc::new(StartupAttempt::new(Some("local")));
    replacement.phase("spawning");
    let serve = async {
        let (mut socket, _) = listener.accept().await.unwrap();
        let mut request = [0; 4096];
        socket.read(&mut request).await.unwrap();
        *state.startup.lock().unwrap() = Some(replacement.clone());
        socket
            .write_all(
                b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
            )
            .await
            .unwrap();
    };
    let (result, ()) = tokio::join!(poll_startup(&state, &connections), serve);
    assert!(result.is_err());
    assert!(old.report().failed_at_ms.is_some());
    let current = state.startup.lock().unwrap().as_ref().unwrap().report();
    assert_eq!(current.attempt_id, replacement.report().attempt_id);
    assert_eq!(current.phase, "spawning");
    assert!(current.failed_at_ms.is_none());
}

#[tokio::test]
async fn known_authorization_failure_revokes_before_later_network_failure() {
    let root = tempfile::tempdir().unwrap();
    let address = closed_address().await;
    let (connections, state, profile, descriptor) = offline_fixture(root.path(), address.clone());
    connections
        .record_offline(profile.clone(), descriptor, connections.offline_revision())
        .await
        .unwrap();
    inspect_connection_result::<()>(
        &state,
        &connections,
        &profile,
        0,
        Err("center_authorization_rejected".into()),
    )
    .await
    .unwrap_err();
    let error = network_error(&address).await;
    inspect_connection_result::<()>(&state, &connections, &profile, 0, Err(error))
        .await
        .unwrap_err();
    assert!(read_offline(&state, &connections).await.unwrap().is_none());
    let reopened = connections::Connections::open(root.path()).unwrap();
    assert!(reopened
        .offline_descriptor(profile)
        .await
        .unwrap()
        .is_none());
}

#[tokio::test]
async fn observed_maintenance_or_epoch_change_retires_last_confirmation() {
    let root = tempfile::tempdir().unwrap();
    let (connections, _, profile, descriptor) =
        offline_fixture(root.path(), closed_address().await);
    for (ready, phase, data, content) in [
        (false, "idle", "data", "content"),
        (true, "clearing", "data", "content"),
        (true, "idle", "restored", "content"),
        (true, "completed", "data", "cleared"),
    ] {
        connections
            .record_offline(
                profile.clone(),
                descriptor.clone(),
                connections.offline_revision(),
            )
            .await
            .unwrap();
        let info = super::super::protocol::ServerInfo {
            server_id: descriptor.server_id.clone(),
            protocol_version: 3,
            service_ready: ready,
            maintenance: super::super::protocol::MaintenanceInfo {
                data_epoch: data.into(),
                content_epoch: content.into(),
                phase: phase.into(),
            },
        };
        connections
            .observe_offline_info(&profile, &info)
            .await
            .unwrap();
        assert!(connections
            .offline_descriptor(profile.clone())
            .await
            .unwrap()
            .is_none());
    }
}

#[tokio::test]
async fn offline_confirmation_requires_fresh_authenticated_ready_identity() {
    let root = tempfile::tempdir().unwrap();
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let (connections, state, profile, _) = offline_fixture(
        root.path(),
        format!("http://{}/api", listener.local_addr().unwrap()),
    );
    let server_id = state.snapshot().unwrap().1.server_id;
    let server = tokio::spawn(send_info(
        listener,
        info_body(&server_id, true, "completed"),
    ));
    let descriptor = confirm_offline(&state, &connections, 0).await.unwrap();
    assert!(descriptor.verified_at_ms > 123);
    assert_eq!(descriptor.server_id, server_id);
    assert_eq!(
        connections.offline_descriptor(profile).await.unwrap(),
        Some(descriptor)
    );
    server.await.unwrap();
}

#[tokio::test]
async fn identity_and_readiness_failures_revoke_saved_descriptor() {
    for (ready, phase, changed_identity) in [
        (false, "idle", false),
        (true, "clearing", false),
        (true, "idle", true),
    ] {
        let root = tempfile::tempdir().unwrap();
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let (connections, state, profile, descriptor) = offline_fixture(
            root.path(),
            format!("http://{}/api", listener.local_addr().unwrap()),
        );
        connections
            .record_offline(
                profile.clone(),
                descriptor.clone(),
                connections.offline_revision(),
            )
            .await
            .unwrap();
        let server_id = if changed_identity {
            uuid::Uuid::new_v4().to_string()
        } else {
            descriptor.server_id
        };
        let server = tokio::spawn(send_info(listener, info_body(&server_id, ready, phase)));
        assert!(confirm_offline(&state, &connections, 0).await.is_err());
        assert!(connections
            .offline_descriptor(profile)
            .await
            .unwrap()
            .is_none());
        server.await.unwrap();
    }
}

#[tokio::test]
async fn delayed_confirmation_cannot_undo_explicit_invalidation_or_switch() {
    for mutation in ["invalidate", "disconnect", "authorization"] {
        let root = tempfile::tempdir().unwrap();
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let (connections, state, profile, descriptor) = offline_fixture(
            root.path(),
            format!("http://{}/api", listener.local_addr().unwrap()),
        );
        let (started_tx, started_rx) = tokio::sync::oneshot::channel();
        let (release_tx, release_rx) = tokio::sync::oneshot::channel();
        let body = info_body(&descriptor.server_id, true, "idle");
        let server = tokio::spawn(async move {
            let (mut socket, _) = listener.accept().await.unwrap();
            let mut request = [0; 4096];
            socket.read(&mut request).await.unwrap();
            started_tx.send(()).unwrap();
            release_rx.await.unwrap();
            socket
                .write_all(
                    format!(
                        "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                        body.len()
                    )
                    .as_bytes(),
                )
                .await
                .unwrap();
        });
        let confirmation = confirm_offline(&state, &connections, 0);
        let invalidate = async {
            started_rx.await.unwrap();
            match mutation {
                "disconnect" => state.disconnect().unwrap(),
                "authorization" => connections
                    .invalidate_offline_for_profile(&profile)
                    .await
                    .unwrap(),
                _ => invalidate_offline(&state, &connections, 0).await.unwrap(),
            }
            release_tx.send(()).unwrap();
        };
        let (result, ()) = tokio::join!(confirmation, invalidate);
        assert!(result.is_err());
        assert!(connections
            .offline_descriptor(profile)
            .await
            .unwrap()
            .is_none());
        server.await.unwrap();
    }
}

#[tokio::test]
async fn optional_snapshot_disk_failure_is_distinct_from_connection_validation_failure() {
    let root = tempfile::tempdir().unwrap();
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let (connections, state, _, descriptor) = offline_fixture(
        root.path(),
        format!("http://{}/api", listener.local_addr().unwrap()),
    );
    fs::create_dir(root.path().join("offline-descriptors.json")).unwrap();
    let server = tokio::spawn(send_info(
        listener,
        info_body(&descriptor.server_id, true, "idle"),
    ));
    assert_eq!(
        confirm_offline(&state, &connections, 0).await.unwrap_err(),
        "offline_snapshot_unavailable"
    );
    assert!(state.snapshot().is_ok());
    server.await.unwrap();
}

#[test]
fn destructive_profile_actions_require_explicit_pending_data_consent() {
    let empty = magi_delivery::QueueStatus::default();
    assert!(require_discard_confirmation(&empty, false).is_ok());
    let queued = magi_delivery::QueueStatus {
        pending: 1,
        failed: 2,
        ..Default::default()
    };
    assert_eq!(
        require_discard_confirmation(&queued, false).unwrap_err(),
        "connection_has_pending_data"
    );
    assert!(require_discard_confirmation(&queued, true).is_ok());
}

#[tokio::test]
async fn stalled_renewal_does_not_block_switch_or_offline_storage() {
    use std::time::Duration;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    let root = tempfile::tempdir().unwrap();
    let connections = connections::Connections::open(root.path()).unwrap();
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = format!("http://{}/api", listener.local_addr().unwrap());
    let id = uuid::Uuid::new_v4().to_string();
    let mut response = connection_info("remote");
    response.profile_id = id.clone();
    response.server_id = uuid::Uuid::new_v4().to_string();
    response.base_url = address.clone();
    let client_id = uuid::Uuid::new_v4().to_string();
    {
        let mut store = connections.store.lock().unwrap();
        let mut data = store.data.clone();
        data.profiles.push(Profile::Remote {
            id: id.clone(),
            name: "Test".into(),
            api_base_url: address,
            server_id: response.server_id.clone(),
            client_id: client_id.clone(),
        });
        data.active_profile_id = Some(id.clone());
        store.save(data).unwrap();
    }
    connections.credentials.put(&id, &"a".repeat(64)).unwrap();
    let state = ConnectionRuntime::default();
    *state.active.lock().unwrap() = Some(ActiveConnection {
        service: None,
        response: response.clone(),
        recovery: Default::default(),
    });
    let (started_tx, started_rx) = tokio::sync::oneshot::channel();
    let (release_tx, release_rx) = tokio::sync::oneshot::channel();
    let server = tokio::spawn(async move {
        let (mut socket, _) = listener.accept().await.unwrap();
        let mut buffer = [0; 8192];
        socket.read(&mut buffer).await.unwrap();
        started_tx.send(()).unwrap();
        release_rx.await.unwrap();
        let body = serde_json::json!({"success": true,"data":{"server_id":response.server_id,"client_id":client_id,"access_token":"b".repeat(64),"expires_at_ms":i64::MAX}}).to_string();
        socket
            .write_all(
                format!(
                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                )
                .as_bytes(),
            )
            .await
            .unwrap();
        let (mut socket, _) = listener.accept().await.unwrap();
        socket.read(&mut buffer).await.unwrap();
        let body = serde_json::json!({"success":true,"data":{"server_id":response.server_id,"protocol_version":magi_service_contract::SERVER_PROTOCOL_VERSION,"service_ready":true,"maintenance":{"phase":"idle","data_epoch":"data","content_epoch":"content"}}}).to_string();
        socket
            .write_all(
                format!(
                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                )
                .as_bytes(),
            )
            .await
            .unwrap();
    });
    let renewal = renew_session(&connections, &state, id);
    let switch = async {
        started_rx.await.unwrap();
        let operation = tokio::time::timeout(Duration::from_millis(250), state.operation.lock())
            .await
            .expect("network I/O must not hold the runtime lock");
        state.disconnect().unwrap();
        tokio::time::timeout(
            Duration::from_millis(250),
            connections.activate("local".into()),
        )
        .await
        .expect("network I/O must not hold the profile lock")
        .unwrap();
        drop(operation);
        release_tx.send(()).unwrap();
    };
    let (result, ()) = tokio::join!(renewal, switch);
    assert_eq!(
        result.err().unwrap(),
        "Connection changed during session renewal"
    );
    assert!(state.snapshot().is_err());
    assert_eq!(
        connections.list().active_profile_id.as_deref(),
        Some("local")
    );
    server.await.unwrap();
}

#[tokio::test]
async fn empty_desktop_state_does_not_own_or_reuse_a_service() {
    let root = tempfile::tempdir().unwrap();
    let connections = connections::Connections::open(root.path()).unwrap();
    let state = ConnectionRuntime::default();
    assert!(state.snapshot().is_err());
    assert!(reuse_local_connection(
        &state,
        &connections,
        "local",
        Arc::new(StartupAttempt::new(Some("local")))
    )
    .await
    .unwrap()
    .is_none());
    assert!(state.startup.lock().unwrap().is_none());
    state.disconnect().unwrap();
    assert!(state.snapshot().is_err());
}

#[tokio::test]
async fn disconnecting_remote_invalidates_client_work_without_a_service_process() {
    let root = tempfile::tempdir().unwrap();
    let connections = connections::Connections::open(root.path()).unwrap();
    let state = ConnectionRuntime::default();
    *state.active.lock().unwrap() = Some(ActiveConnection {
        recovery: Default::default(),
        service: None,
        response: connection_info("remote"),
    });
    assert!(reuse_local_connection(
        &state,
        &connections,
        "remote",
        Arc::new(StartupAttempt::new(Some("remote")))
    )
    .await
    .unwrap()
    .is_none());
    let (generation, info) = state.snapshot().unwrap();
    assert!(info.local_service_pid.is_none());
    assert!(state.is_current(generation));
    state.disconnect().unwrap();
    assert!(!state.is_current(generation));
    assert!(state.snapshot().is_err());
    // Reconnecting the same profile must not revive work from the old connection.
    *state.active.lock().unwrap() = Some(ActiveConnection {
        recovery: Default::default(),
        service: None,
        response: connection_info("remote"),
    });
    assert!(!state.is_current(generation));
    assert!(state.is_current(state.snapshot().unwrap().0));
}

#[cfg(unix)]
#[tokio::test]
async fn local_reuse_refreshes_data_epoch_without_replacing_the_connection() {
    use std::os::unix::fs::PermissionsExt;
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let root = std::env::temp_dir().join(format!("magi-reuse-{}", uuid::Uuid::new_v4()));
    fs::create_dir_all(&root).unwrap();
    let binary = root.join("service");
    fs::write(&binary, format!("#!/bin/sh\nread bootstrap\nprintf '{{\"baseUrl\":\"http://{address}/api\",\"serverPid\":%s}}\\n' \"$$\"\nwhile IFS= read -r line; do :; done\n")).unwrap();
    fs::set_permissions(&binary, fs::Permissions::from_mode(0o700)).unwrap();
    let service = service_host::LocalService::start(
        &binary,
        &ServerConfig::for_development(&root, root.join("data")),
        &root.join("config.json"),
        root.join("service.log"),
        Arc::new(crate::startup_diagnostics::StartupAttempt::new(Some(
            "local",
        ))),
    )
    .unwrap();
    let pid = service.pid();
    let server = tokio::spawn(async move {
        let (mut socket, _) = listener.accept().await.unwrap();
        let mut request = [0; 4096];
        let length = socket.read(&mut request).await.unwrap();
        assert!(String::from_utf8_lossy(&request[..length]).starts_with("GET /api/server/info "));
        let body = serde_json::json!({"success":true,"data":{"server_id":"center","protocol_version":3,"service_ready":true,"maintenance":{"data_epoch":"new-epoch","content_epoch":"content","phase":"completed"}}}).to_string();
        socket.write_all(format!("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", body.len(), body).as_bytes()).await.unwrap();
    });
    let state = ConnectionRuntime::default();
    *state.active.lock().unwrap() = Some(ActiveConnection {
        recovery: Default::default(),
        service: Some(service),
        response: ConnectionInfo {
            connection_generation: 0,
            ok: true,
            base_url: format!("http://{address}/api"),
            session_token: "owner-access".into(),
            server_id: "center".into(),
            profile_id: "local".into(),
            mode: "local".into(),
            data_epoch: "old-epoch".into(),
            content_epoch: "content".into(),
            expires_at_ms: None,
            local_service_pid: Some(pid),
        },
    });
    let connections = connections::Connections::open(&root.join("connections")).unwrap();
    let response = reuse_local_connection(
        &state,
        &connections,
        "local",
        Arc::new(StartupAttempt::new(Some("local"))),
    )
    .await
    .unwrap()
    .unwrap();
    assert_eq!(response.data_epoch, "new-epoch");
    assert_eq!(response.local_service_pid, Some(pid));
    assert_eq!(
        state
            .active
            .lock()
            .unwrap()
            .as_ref()
            .unwrap()
            .response
            .data_epoch,
        "new-epoch"
    );
    assert_eq!(state.generation.load(Ordering::Acquire), 0);
    server.await.unwrap();
    state.shutdown().unwrap();
    fs::remove_dir_all(root).unwrap();
}
