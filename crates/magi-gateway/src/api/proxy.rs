use axum::{
    body::Body,
    extract::{Request, State},
    http::StatusCode,
    response::{IntoResponse, Response},
};
use base64::Engine;
use http_body_util::BodyExt;
use serde_json::Value;
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use tokio::io::AsyncWriteExt;

use super::state::ApiState;

const MAX_PROXY_BODY_BYTES: usize = 10 * 1024 * 1024;
const BODY_FILE_PREFIX: &str = "magi-ipc-body-";

/// RAII guard for a temp file staged for IPC body forwarding.
///
/// The file is deleted when this guard goes out of scope — including on
/// panic, early return, and axum future cancellation (browser tab closed,
/// client disconnected mid-request). When it owns an open streaming file,
/// the descriptor is dropped before deletion so cleanup also works on
/// Windows.
///
/// After staging succeeds, the guard stays alive until `ipc.request().await`
/// returns, so Python has already read the staged body before deletion.
/// Earlier exits clean up immediately.
struct StagedBodyGuard {
    path: Option<PathBuf>,
    streaming_file: Option<tokio::fs::File>,
}

impl StagedBodyGuard {
    fn new(path: Option<PathBuf>) -> Self {
        Self {
            path,
            streaming_file: None,
        }
    }

    fn with_streaming_file(path: PathBuf, file: tokio::fs::File) -> Self {
        Self {
            path: Some(path),
            streaming_file: Some(file),
        }
    }

    fn streaming_file_mut(&mut self) -> &mut tokio::fs::File {
        self.streaming_file
            .as_mut()
            .expect("streaming staged file must be available")
    }

    fn close_streaming_file(&mut self) {
        self.streaming_file.take();
    }

    fn disarm(&mut self) {
        self.close_streaming_file();
        self.path = None;
    }
}

impl Drop for StagedBodyGuard {
    fn drop(&mut self) {
        self.close_streaming_file();
        if let Some(path) = self.path.take() {
            let _ = std::fs::remove_file(path);
        }
    }
}

pub async fn proxy_handler(State(state): State<ApiState>, req: Request) -> impl IntoResponse {
    match state.ipc_client.current() {
        Ok(client) => {
            let cancellation = req
                .extensions()
                .get::<super::request_lifetime::ReadCancellation>()
                .cloned();
            let forward = ipc_proxy(&client, req, MAX_PROXY_BODY_BYTES);
            if let Some(cancellation) = cancellation {
                tokio::select! {
                    biased;
                    _ = cancellation.cancelled() => {
                        // The HTTP caller is gone. Dropping the IPC future sends ipc.cancel.
                        StatusCode::from_u16(499).expect("valid cancelled request status").into_response()
                    }
                    response = forward => response,
                }
            } else {
                forward.await
            }
        }
        Err(_) => runtime_unavailable(),
    }
}

pub async fn attachment_upload_proxy_handler(
    State(state): State<ApiState>,
    req: Request,
) -> impl IntoResponse {
    let client = match state.ipc_client.current() {
        Ok(client) => client,
        Err(_) => return runtime_unavailable(),
    };
    attachment_upload_ipc_proxy(
        &client,
        req,
        super::messages::MAX_ATTACHMENT_UPLOAD_BODY_BYTES,
    )
    .await
}

fn runtime_unavailable() -> Response {
    (StatusCode::SERVICE_UNAVAILABLE, axum::Json(serde_json::json!({
        "success": false, "error_code": "IPC_UNAVAILABLE", "message": "Python runtime is unavailable"
    }))).into_response()
}

async fn attachment_upload_ipc_proxy(
    ipc: &crate::ipc::IpcClient,
    req: Request,
    max_body_bytes: usize,
) -> Response {
    let method = req.method().to_string();
    let path = req.uri().path().to_string();
    let query = sanitize_forward_query(req.uri().query());
    let headers = collect_forward_headers(&req);
    let staged_path = new_staged_body_path();
    let staged_file = match create_secure_staged_file(&staged_path) {
        Ok(file) => tokio::fs::File::from_std(file),
        Err(_) => {
            return (
                StatusCode::INTERNAL_SERVER_ERROR,
                "Failed to stage request body for IPC forwarding",
            )
                .into_response();
        }
    };
    let mut staged_guard = StagedBodyGuard::with_streaming_file(staged_path.clone(), staged_file);

    match stream_body_to_file(
        req.into_body(),
        staged_guard.streaming_file_mut(),
        max_body_bytes,
    )
    .await
    {
        Ok(()) => {}
        Err(StageBodyError::TooLarge | StageBodyError::Read) => {
            return (StatusCode::BAD_REQUEST, "Request body too large or invalid").into_response();
        }
        Err(StageBodyError::Io) => {
            return (
                StatusCode::INTERNAL_SERVER_ERROR,
                "Failed to stage request body for IPC forwarding",
            )
                .into_response();
        }
    }
    staged_guard.close_streaming_file();

    let params = build_staged_ipc_params(method, path, query, headers, &staged_path);
    let _staged_guard = staged_guard;
    match ipc.request("api.forward", Some(params)).await {
        Ok(result) => build_response_from_ipc(result),
        Err(e) => ipc_failure_response(e),
    }
}

async fn ipc_proxy(ipc: &crate::ipc::IpcClient, req: Request, max_body_bytes: usize) -> Response {
    let method = req.method().to_string();
    let path = req.uri().path().to_string();
    let query = sanitize_forward_query(req.uri().query());

    let headers = collect_forward_headers(&req);

    // Read body
    let body_bytes = match axum::body::to_bytes(req.into_body(), max_body_bytes).await {
        Ok(b) => b,
        Err(_) => return (StatusCode::BAD_REQUEST, "Request body too large").into_response(),
    };

    let (params, staged_body_path) =
        match build_ipc_params(method, path, query, headers, &body_bytes) {
            Ok(value) => value,
            Err(_) => {
                return (
                    StatusCode::INTERNAL_SERVER_ERROR,
                    "Failed to stage request body for IPC forwarding",
                )
                    .into_response();
            }
        };

    // Bind the staged file to a RAII guard immediately so it gets cleaned up
    // on every exit path — including future cancellation if the client
    // disconnects mid-request. The guard outlives the `ipc.request` await,
    // so Python is guaranteed to have read the file by the time we delete.
    let _staged_guard = StagedBodyGuard::new(staged_body_path);

    match ipc.request("api.forward", Some(params)).await {
        Ok(result) => build_response_from_ipc(result),
        Err(e) => ipc_failure_response(e),
    }
}

fn ipc_failure_response(error: crate::ipc::protocol::IpcError) -> Response {
    let (status, code) = match error.code {
        -32001 => (StatusCode::SERVICE_UNAVAILABLE, "IPC_BUSY"),
        -32002 => (StatusCode::GATEWAY_TIMEOUT, "IPC_READ_TIMEOUT"),
        -32003 | -5 => (StatusCode::GATEWAY_TIMEOUT, "IPC_OUTCOME_UNKNOWN"),
        _ => (StatusCode::BAD_GATEWAY, "IPC_UNAVAILABLE"),
    };
    (status, axum::Json(serde_json::json!({
        "success": false, "error_code": code, "message": error.message,
        "admitted": match error.code { -32001 => Some(false), -32002 | -32003 => Some(true), _ => None },
    }))).into_response()
}

fn collect_forward_headers(request: &Request) -> serde_json::Map<String, Value> {
    let mut headers = serde_json::Map::new();
    for (name, value) in request.headers() {
        let name_lower = name.as_str().to_ascii_lowercase();
        if name_lower == "connection"
            || name_lower == "content-length"
            || name_lower == "transfer-encoding"
            || name_lower == "x-magi-client-id"
            || name_lower == "x-magi-collector-source"
            || name_lower == super::security::SESSION_TOKEN_HEADER
        {
            continue;
        }
        if let Ok(v) = value.to_str() {
            headers.insert(name.to_string(), Value::String(v.to_string()));
        }
    }
    if let Some(client) = request
        .extensions()
        .get::<super::security::AuthenticatedClient>()
    {
        headers.insert(
            "x-magi-client-id".into(),
            Value::String(client.client_id.clone()),
        );
    }
    if let Some(scope) = request.extensions().get::<crate::auth::CollectorScope>() {
        headers.insert(
            "x-magi-collector-source".into(),
            Value::String(scope.source_type.clone()),
        );
    }
    headers
}

fn sanitize_forward_query(query: Option<&str>) -> String {
    let Some(query) = query else {
        return String::new();
    };
    form_urlencoded::Serializer::new(String::new())
        .extend_pairs(
            form_urlencoded::parse(query.as_bytes())
                .filter(|(key, _)| key != super::security::RESOURCE_TICKET_QUERY),
        )
        .finish()
}

#[derive(Debug, PartialEq, Eq)]
enum StageBodyError {
    TooLarge,
    Read,
    Io,
}

async fn stream_body_to_file(
    mut body: Body,
    file: &mut tokio::fs::File,
    max_body_bytes: usize,
) -> Result<(), StageBodyError> {
    let mut total_bytes = 0usize;
    while let Some(frame) = body.frame().await {
        let frame = frame.map_err(|_| StageBodyError::Read)?;
        let Ok(data) = frame.into_data() else {
            continue;
        };
        total_bytes = total_bytes
            .checked_add(data.len())
            .ok_or(StageBodyError::TooLarge)?;
        if total_bytes > max_body_bytes {
            return Err(StageBodyError::TooLarge);
        }
        file.write_all(&data)
            .await
            .map_err(|_| StageBodyError::Io)?;
    }
    file.flush().await.map_err(|_| StageBodyError::Io)?;
    Ok(())
}

fn build_staged_ipc_params(
    method: String,
    path: String,
    query: String,
    headers: serde_json::Map<String, Value>,
    staged_path: &std::path::Path,
) -> Value {
    serde_json::json!({
        "method": method,
        "path": path,
        "query": query,
        "headers": headers,
        "body_file_path": staged_path.to_string_lossy(),
    })
}

fn build_ipc_params(
    method: String,
    path: String,
    query: String,
    headers: serde_json::Map<String, Value>,
    body_bytes: &[u8],
) -> std::io::Result<(Value, Option<PathBuf>)> {
    let mut params = serde_json::Map::new();
    params.insert("method".to_string(), Value::String(method));
    params.insert("path".to_string(), Value::String(path));
    params.insert("query".to_string(), Value::String(query));
    params.insert("headers".to_string(), Value::Object(headers));

    if !body_bytes.is_empty() {
        if let Ok(json_body) = serde_json::from_slice::<Value>(body_bytes) {
            params.insert("body".to_string(), json_body);
        } else {
            let staged_path = stage_request_body(body_bytes)?;
            params.insert(
                "body_file_path".to_string(),
                Value::String(staged_path.to_string_lossy().into_owned()),
            );
            return Ok((Value::Object(params), Some(staged_path)));
        }
    }

    Ok((Value::Object(params), None))
}

fn stage_request_body(body_bytes: &[u8]) -> std::io::Result<PathBuf> {
    let path = new_staged_body_path();
    let mut file = create_secure_staged_file(&path)?;
    let mut guard = StagedBodyGuard::new(Some(path.clone()));
    let write_result = file.write_all(body_bytes).and_then(|_| file.flush());
    drop(file);
    write_result?;
    guard.disarm();
    Ok(path)
}

fn new_staged_body_path() -> PathBuf {
    std::env::temp_dir().join(format!("{BODY_FILE_PREFIX}{}", uuid::Uuid::new_v4()))
}

fn create_secure_staged_file(path: &std::path::Path) -> std::io::Result<fs::File> {
    let mut options = fs::OpenOptions::new();
    options.create_new(true).write(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    options.open(path)
}

fn build_response_from_ipc(result: Value) -> Response {
    let status = result.get("status").and_then(|s| s.as_u64()).unwrap_or(200) as u16;

    let status_code = StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    let is_json = result
        .get("headers")
        .and_then(Value::as_object)
        .and_then(|headers| {
            headers.iter().find_map(|(key, value)| {
                key.eq_ignore_ascii_case("content-type")
                    .then(|| value.as_str())
                    .flatten()
            })
        })
        .is_some_and(|content_type| {
            let media_type = content_type
                .split(';')
                .next()
                .unwrap_or("")
                .trim()
                .to_ascii_lowercase();
            media_type == "application/json" || media_type.ends_with("+json")
        });

    let body_bytes = match result.get("body_encoding").and_then(|s| s.as_str()) {
        Some("raw_json") => result
            .get("body_raw")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .as_bytes()
            .to_vec(),
        Some("base64") => result
            .get("body_base64")
            .and_then(|value| value.as_str())
            .and_then(|payload| {
                base64::engine::general_purpose::STANDARD
                    .decode(payload)
                    .ok()
            })
            .unwrap_or_default(),
        _ => match result.get("body") {
            Some(value) if is_json => serde_json::to_vec(value).unwrap_or_default(),
            Some(Value::String(text)) => text.as_bytes().to_vec(),
            Some(Value::Null) | None => Vec::new(),
            Some(other) => serde_json::to_vec(other).unwrap_or_default(),
        },
    };

    let mut builder = Response::builder().status(status_code);

    // Forward content-type header if present
    if let Some(headers) = result.get("headers").and_then(|h| h.as_object()) {
        for (key, val) in headers {
            if let Some(v) = val.as_str() {
                let key_lower = key.to_lowercase();
                // Skip hop-by-hop and length headers — hyper computes
                // content-length from the actual body we send.
                if key_lower == "transfer-encoding"
                    || key_lower == "connection"
                    || key_lower == "content-length"
                {
                    continue;
                }
                if let Ok(name) = axum::http::header::HeaderName::from_bytes(key.as_bytes()) {
                    builder = builder.header(name, v);
                }
            }
        }
    }

    builder.body(Body::from(body_bytes)).unwrap_or_else(|_| {
        (StatusCode::INTERNAL_SERVER_ERROR, "Response build error").into_response()
    })
}

#[cfg(test)]
mod tests;
