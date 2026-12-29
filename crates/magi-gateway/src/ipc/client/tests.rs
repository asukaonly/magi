use super::*;
use tokio::io::{duplex, split};

#[tokio::test]
async fn completed_response_survives_worker_eof() {
    let (stream, worker) = duplex(4096);
    let (reader, writer) = split(stream);
    let (client, _events) = IpcClient::start(BufReader::new(reader), writer).unwrap();
    let worker_task = tokio::spawn(async move {
        let (reader, mut writer) = split(worker);
        let line = BufReader::new(reader)
            .lines()
            .next_line()
            .await
            .unwrap()
            .unwrap();
        let request: Value = serde_json::from_str(&line).unwrap();
        let response = serde_json::json!({"id": request["id"], "result": "committed"});
        writer
            .write_all(format!("{response}\n").as_bytes())
            .await
            .unwrap();
    });
    assert_eq!(client.request("commit", None).await.unwrap(), "committed");
    worker_task.await.unwrap();
}

#[tokio::test]
async fn replacing_worker_fails_old_request_without_replaying_it() {
    let (old_stream, old_worker) = duplex(4096);
    let (reader, writer) = split(old_stream);
    let (old_client, _events) = IpcClient::start(BufReader::new(reader), writer).unwrap();
    let connection = Arc::new(crate::ipc::RuntimeConnection::connected(Arc::new(
        old_client,
    )));
    let (received_tx, received_rx) = oneshot::channel();
    let old_worker_task = tokio::spawn(async move {
        let mut reader = BufReader::new(old_worker);
        let mut line = String::new();
        reader.read_line(&mut line).await.unwrap();
        received_tx.send(()).unwrap();
        line.clear();
        assert_eq!(reader.read_line(&mut line).await.unwrap(), 0);
    });
    let old_request = {
        let connection = Arc::clone(&connection);
        tokio::spawn(async move {
            connection
                .request_with_timeout("task.create", None, Duration::from_secs(30))
                .await
        })
    };
    received_rx.await.unwrap();

    let (new_stream, new_worker) = duplex(4096);
    let (reader, writer) = split(new_stream);
    let (new_client, _events) = IpcClient::start(BufReader::new(reader), writer).unwrap();
    assert_eq!(connection.replace(Some(Arc::new(new_client))), 2);
    assert!(tokio::time::timeout(Duration::from_secs(1), old_request)
        .await
        .unwrap()
        .unwrap()
        .is_err());
    old_worker_task.await.unwrap();

    let new_worker_task = tokio::spawn(async move {
        let (reader, mut writer) = split(new_worker);
        let mut lines = BufReader::new(reader).lines();
        let request: Value =
            serde_json::from_str(&lines.next_line().await.unwrap().unwrap()).unwrap();
        assert_eq!(request["method"], "runtime.ready");
        let response = serde_json::json!({"id": request["id"], "result": {"ready": true}});
        writer
            .write_all(format!("{response}\n").as_bytes())
            .await
            .unwrap();
        // Keep the new worker connected until the owner explicitly disconnects.
        assert!(lines.next_line().await.unwrap().is_none());
    });
    let result = connection
        .request_with_timeout("runtime.ready", None, Duration::from_secs(1))
        .await
        .unwrap();
    assert_eq!(result["ready"], true);
    connection.replace(None);
    assert!(connection.current().is_err());
    new_worker_task.await.unwrap();
}

#[tokio::test]
async fn cancelled_request_releases_its_pending_slot() {
    let (stream, worker) = duplex(4096);
    let (reader, writer) = split(stream);
    let (client, _events) = IpcClient::start(BufReader::new(reader), writer).unwrap();
    let request = {
        let client = client.clone();
        tokio::spawn(async move { client.request("wait", None).await })
    };
    let mut reader = BufReader::new(worker);
    reader.read_line(&mut String::new()).await.unwrap();
    request.abort();
    let _ = request.await;
    assert!(client.pending.lock().unwrap().is_empty());
    client.disconnect();
    assert!(client.request("later", None).await.is_err());
}

#[tokio::test]
async fn abandoned_read_sends_cancellation_to_worker() {
    check_read_cancellation("GET", "/api/config").await;
    check_read_cancellation("POST", "/api/timeline/discover").await;
    check_read_cancellation("POST", "/api/timeline/album").await;
    check_read_cancellation("POST", "/api/timeline/album/imports").await;
    check_read_cancellation("POST", "/api/memory/search").await;
    check_read_cancellation("POST", "/api/memory/search/preview").await;
}

async fn check_read_cancellation(method: &'static str, path: &'static str) {
    let (stream, worker) = duplex(4096);
    let (reader, writer) = split(stream);
    let (client, _events) = IpcClient::start(BufReader::new(reader), writer).unwrap();
    let request = {
        let client = client.clone();
        tokio::spawn(async move {
            client
                .request(
                    "api.forward",
                    Some(serde_json::json!({"method":method, "path":path})),
                )
                .await
        })
    };
    let mut lines = BufReader::new(worker).lines();
    let sent: Value = serde_json::from_str(&lines.next_line().await.unwrap().unwrap()).unwrap();
    request.abort();
    let _ = request.await;
    let cancellation = tokio::time::timeout(Duration::from_secs(1), lines.next_line())
        .await
        .unwrap()
        .unwrap()
        .unwrap();
    let cancellation: Value = serde_json::from_str(&cancellation).unwrap();
    assert_eq!(cancellation["method"], "ipc.cancel");
    assert_eq!(cancellation["params"]["id"], sent["id"]);
    client.disconnect();
}

#[test]
fn only_read_operations_are_cancellable() {
    assert!(is_read_request("runtime.ready", None));
    assert!(is_read_request(
        "api.forward",
        Some(&serde_json::json!({"method":"GET"}))
    ));
    assert!(!is_read_request(
        "api.forward",
        Some(&serde_json::json!({"method":"POST"}))
    ));
    for path in [
        "/api/timeline/discover",
        "/api/timeline/album",
        "/api/timeline/album/imports",
        "/api/memory/search",
        "/api/memory/search/preview",
    ] {
        let long = serde_json::json!({"method":"POST","path":path});
        assert!(is_read_request("api.forward", Some(&long)));
        assert!(!is_short_read("api.forward", Some(&long)));
    }
    for (method, path) in [
        ("POST", "/api/timeline/revisit-feedback"),
        ("POST", "/api/timeline/keeps"),
        ("POST", "/api/timeline/reflections"),
        ("POST", "/api/timeline/seals"),
        ("POST", "/api/memory/search/preview/delete"),
        ("POST", "/api/memory/forget/source/preview"),
        ("PUT", "/api/memory/search"),
    ] {
        let other = serde_json::json!({"method":method,"path":path});
        assert!(!is_read_request("api.forward", Some(&other)));
    }
    assert!(!is_read_request("commit", None));
}

#[tokio::test]
async fn pending_business_requests_cannot_consume_control_capacity() {
    let (stream, _blocked_worker) = duplex(4096);
    let (reader, writer) = split(stream);
    let (client, _events) = IpcClient::start(BufReader::new(reader), writer).unwrap();
    let mut requests = tokio::task::JoinSet::new();
    for _ in 0..BUSINESS_REQUEST_LIMIT {
        let client = client.clone();
        requests.spawn(async move { client.request("work", None).await });
    }
    tokio::time::timeout(Duration::from_secs(1), async {
        while client.pending.lock().unwrap().len() != BUSINESS_REQUEST_LIMIT {
            tokio::task::yield_now().await;
        }
    })
    .await
    .unwrap();
    assert_eq!(
        client.request("overflow", None).await.unwrap_err().code,
        -32001
    );
    let health = client
        .request_with_timeout("ping", None, Duration::from_millis(10))
        .await
        .unwrap_err();
    assert_eq!(health.code, -5); // Admitted independently; the worker did not reply.
    assert_eq!(client.pending.lock().unwrap().len(), BUSINESS_REQUEST_LIMIT);
    requests.abort_all();
    while requests.join_next().await.is_some() {}
    assert_eq!(
        client.business_slots.available_permits(),
        BUSINESS_REQUEST_LIMIT
    );
    client.disconnect();
}

#[tokio::test]
async fn authentication_sends_the_credential_as_the_first_frame() {
    let (client_stream, server_stream) = duplex(4096);
    let server = tokio::spawn(async move {
        let (reader, mut writer) = split(server_stream);
        let mut lines = BufReader::new(reader).lines();
        let line = lines.next_line().await.unwrap().unwrap();
        let request: Value = serde_json::from_str(&line).unwrap();
        assert_eq!(request["method"], IPC_AUTH_METHOD);
        assert_eq!(request["params"]["token"], "internal-secret");

        let response = serde_json::json!({
            "id": request["id"],
            "result": {"authenticated": true},
        });
        writer
            .write_all(format!("{response}\n").as_bytes())
            .await
            .unwrap();
        writer.flush().await.unwrap();
    });

    let (reader, mut writer) = split(client_stream);
    let mut reader = BufReader::new(reader);
    IpcClient::authenticate(&mut reader, &mut writer, "internal-secret")
        .await
        .unwrap();
    server.await.unwrap();
}

#[tokio::test]
async fn authentication_rejects_an_error_response() {
    let (client_stream, server_stream) = duplex(4096);
    let server = tokio::spawn(async move {
        let (reader, mut writer) = split(server_stream);
        let mut lines = BufReader::new(reader).lines();
        let line = lines.next_line().await.unwrap().unwrap();
        let request: Value = serde_json::from_str(&line).unwrap();
        let response = serde_json::json!({
            "id": request["id"],
            "error": {"code": -1, "message": "denied"},
        });
        writer
            .write_all(format!("{response}\n").as_bytes())
            .await
            .unwrap();
        writer.flush().await.unwrap();
    });

    let (reader, mut writer) = split(client_stream);
    let mut reader = BufReader::new(reader);
    let error = IpcClient::authenticate(&mut reader, &mut writer, "wrong-secret")
        .await
        .unwrap_err();
    assert_eq!(error, "IPC authentication failed");
    server.await.unwrap();
}

#[tokio::test]
async fn authentication_rejects_a_closed_connection() {
    let (client_stream, server_stream) = duplex(4096);
    let server = tokio::spawn(async move {
        let (reader, _writer) = split(server_stream);
        let mut lines = BufReader::new(reader).lines();
        let _ = lines.next_line().await.unwrap();
    });

    let (reader, mut writer) = split(client_stream);
    let mut reader = BufReader::new(reader);
    let error = IpcClient::authenticate(&mut reader, &mut writer, "internal-secret")
        .await
        .unwrap_err();
    assert_eq!(error, "IPC authentication failed");
    server.await.unwrap();
}
