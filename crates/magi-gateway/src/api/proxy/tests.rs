use super::{
    build_ipc_params, build_response_from_ipc, create_secure_staged_file, stream_body_to_file,
    StageBodyError, StagedBodyGuard, BODY_FILE_PREFIX,
};
use axum::body::{Body, Bytes};
use axum::http::StatusCode;
use futures_util::stream;
use http_body_util::BodyExt;
use serde_json::json;
use std::convert::Infallible;
use std::sync::{
    atomic::{AtomicUsize, Ordering},
    Arc,
};
use tokio::io::AsyncWriteExt;

#[tokio::test]
async fn overloaded_and_uncertain_calls_have_distinct_http_contracts() {
    for (code, status, error_code, admitted) in [
        (-32001, StatusCode::SERVICE_UNAVAILABLE, "IPC_BUSY", false),
        (
            -32003,
            StatusCode::GATEWAY_TIMEOUT,
            "IPC_OUTCOME_UNKNOWN",
            true,
        ),
    ] {
        let response = super::ipc_failure_response(crate::ipc::protocol::IpcError {
            code,
            message: "bounded work".into(),
        });
        assert_eq!(response.status(), status);
        let body = axum::body::to_bytes(response.into_body(), 4096)
            .await
            .unwrap();
        let value: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(value["error_code"], error_code);
        assert_eq!(value["admitted"], admitted);
    }
}

#[test]
fn forwarded_peer_identity_is_issued_by_authentication() {
    let mut request = axum::http::Request::builder()
        .header("x-magi-client-id", "spoofed")
        .header("x-magi-collector-source", "spoofed")
        .body(Body::empty())
        .unwrap();
    assert!(!super::collect_forward_headers(&request).contains_key("x-magi-client-id"));
    assert!(!super::collect_forward_headers(&request).contains_key("x-magi-collector-source"));
    request
        .extensions_mut()
        .insert(crate::auth::CollectorScope {
            connection_id: "connection".into(),
            source_type: "git_activity".into(),
        });
    assert_eq!(
        super::collect_forward_headers(&request)["x-magi-collector-source"],
        "git_activity"
    );
    request
        .extensions_mut()
        .insert(crate::api::security::AuthenticatedClient {
            client_id: "paired-device".into(),
        });
    assert_eq!(
        super::collect_forward_headers(&request)["x-magi-client-id"],
        "paired-device"
    );
}

#[test]
fn stages_binary_request_body_in_temp_file() {
    let (params, staged_path) = build_ipc_params(
        "POST".to_string(),
        "/api/upload".to_string(),
        "".to_string(),
        serde_json::Map::new(),
        b"\x89PNG\r\n",
    )
    .expect("build proxy params");

    let staged_path = staged_path.expect("staged file path");
    assert_eq!(
        params
            .get("body_file_path")
            .and_then(|value| value.as_str()),
        Some(staged_path.to_string_lossy().as_ref())
    );
    assert_eq!(std::fs::read(&staged_path).unwrap(), b"\x89PNG\r\n");
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(
            std::fs::metadata(&staged_path)
                .unwrap()
                .permissions()
                .mode()
                & 0o777,
            0o600
        );
    }
    assert!(params.get("body").is_none());

    std::fs::remove_file(staged_path).unwrap();
}

#[test]
fn keeps_json_request_body_structured() {
    let (params, staged_path) = build_ipc_params(
        "POST".to_string(),
        "/api/echo".to_string(),
        "".to_string(),
        serde_json::Map::new(),
        br#"{"ok":true}"#,
    )
    .expect("build proxy params");

    assert_eq!(params.get("body"), Some(&json!({"ok": true})));
    assert!(params.get("body_file_path").is_none());
    assert!(staged_path.is_none());
}

#[tokio::test]
async fn preserves_json_scalars_and_empty_http_bodies() {
    for (payload, expected_status, expected_body) in [
        (
            json!({"status": 201, "headers": {"content-type": "application/json"}, "body_encoding": "raw_json", "body_raw": "{ \"name\": \"旅\" }\n"}),
            201,
            "{ \"name\": \"旅\" }\n",
        ),
        (
            json!({"status": 200, "headers": {"content-type": "application/json"}, "body": null}),
            200,
            "null",
        ),
        (
            json!({"status": 200, "headers": {"Content-Type": "application/problem+json; charset=utf-8"}, "body": "failure"}),
            200,
            "\"failure\"",
        ),
        (
            json!({"status": 200, "headers": {"content-type": "text/plain"}, "body": "plain text"}),
            200,
            "plain text",
        ),
        (json!({"status": 204}), 204, ""),
    ] {
        let response = build_response_from_ipc(payload);
        assert_eq!(response.status().as_u16(), expected_status);
        let body = response.into_body().collect().await.unwrap().to_bytes();
        assert_eq!(&body[..], expected_body.as_bytes());
    }
}

#[tokio::test]
async fn decodes_base64_binary_body() {
    let response = build_response_from_ipc(json!({
        "status": 200,
        "headers": {
            "content-type": "image/png",
            "content-disposition": "inline; filename=\"photo.png\""
        },
        "body_encoding": "base64",
        "body_base64": "iVBORw0K"
    }));

    assert_eq!(response.status(), StatusCode::OK);
    assert_eq!(response.headers().get("content-type").unwrap(), "image/png");

    let body = response.into_body().collect().await.unwrap().to_bytes();
    assert_eq!(&body[..], b"\x89PNG\r\n");
}

#[tokio::test]
async fn streams_request_chunks_directly_to_staged_file() {
    let staged_path =
        std::env::temp_dir().join(format!("{BODY_FILE_PREFIX}test-{}", uuid::Uuid::new_v4()));
    let chunks = [b"alpha".as_slice(), b"-".as_slice(), b"omega".as_slice()]
        .into_iter()
        .map(|chunk| Ok::<Bytes, Infallible>(Bytes::copy_from_slice(chunk)));
    let body = Body::from_stream(stream::iter(chunks));
    let staged_file = tokio::fs::File::from_std(create_secure_staged_file(&staged_path).unwrap());
    let mut guard = StagedBodyGuard::with_streaming_file(staged_path.clone(), staged_file);

    stream_body_to_file(body, guard.streaming_file_mut(), 32)
        .await
        .expect("stream staged body");
    guard.close_streaming_file();

    assert_eq!(std::fs::read(&staged_path).unwrap(), b"alpha-omega");
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(
            std::fs::metadata(&staged_path)
                .unwrap()
                .permissions()
                .mode()
                & 0o777,
            0o600
        );
    }
    drop(guard);
    assert!(!staged_path.exists());
}

#[tokio::test]
async fn streaming_limit_stops_polling_and_guard_cleans_partial_file() {
    let staged_path =
        std::env::temp_dir().join(format!("{BODY_FILE_PREFIX}test-{}", uuid::Uuid::new_v4()));
    let chunks_polled = Arc::new(AtomicUsize::new(0));
    let observed = Arc::clone(&chunks_polled);
    let chunks = (0..10).map(move |_| {
        observed.fetch_add(1, Ordering::SeqCst);
        Ok::<Bytes, Infallible>(Bytes::from_static(b"1234"))
    });
    let body = Body::from_stream(stream::iter(chunks));
    let staged_file = tokio::fs::File::from_std(create_secure_staged_file(&staged_path).unwrap());
    let mut guard = StagedBodyGuard::with_streaming_file(staged_path.clone(), staged_file);

    let result = stream_body_to_file(body, guard.streaming_file_mut(), 9).await;

    assert_eq!(result, Err(StageBodyError::TooLarge));
    assert_eq!(chunks_polled.load(Ordering::SeqCst), 3);
    guard.streaming_file_mut().flush().await.unwrap();
    guard.close_streaming_file();
    assert_eq!(std::fs::read(&staged_path).unwrap(), b"12341234");
    drop(guard);
    assert!(!staged_path.exists());
}

#[tokio::test]
async fn cancelling_stream_closes_file_before_temp_cleanup() {
    let staged_path =
        std::env::temp_dir().join(format!("{BODY_FILE_PREFIX}test-{}", uuid::Uuid::new_v4()));
    let staged_file = tokio::fs::File::from_std(create_secure_staged_file(&staged_path).unwrap());
    let mut guard = StagedBodyGuard::with_streaming_file(staged_path.clone(), staged_file);
    let body = Body::from_stream(stream::pending::<Result<Bytes, Infallible>>());

    let streaming =
        tokio::spawn(
            async move { stream_body_to_file(body, guard.streaming_file_mut(), 32).await },
        );
    tokio::task::yield_now().await;
    streaming.abort();
    assert!(streaming.await.is_err());
    assert!(!staged_path.exists());
}
