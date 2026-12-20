//! Authenticated forwarding for the sample worker. No native deployment routes.

use super::{proxy, security, state::ApiState};
use axum::{
    body::{to_bytes, Body},
    extract::{Request, State},
    http::{header::CONTENT_TYPE, HeaderValue, Method, StatusCode},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    Router,
};
use std::sync::Arc;

pub fn build_demo_router(state: ApiState) -> Router {
    let cors = state.security.cors_layer();
    let security = Arc::clone(&state.security);
    Router::new()
        .fallback(forward_sample)
        .layer(middleware::from_fn(move |request, next| {
            let security = Arc::clone(&security);
            async move { security::enforce_gateway_access(security, request, next).await }
        }))
        .layer(cors)
        .layer(middleware::from_fn(require_demo_path))
        .with_state(state)
}

// Exclude deployment paths before even the pairing and session middleware.
async fn require_demo_path(request: Request, next: Next) -> Response {
    let Some(path) = request.uri().path().strip_prefix("/api/demo/") else {
        return StatusCode::NOT_FOUND.into_response();
    };
    if path
        .split('/')
        .any(|s| s.is_empty() || s == "." || s == ".." || s.contains(['%', '\\']))
    {
        return StatusCode::NOT_FOUND.into_response();
    }
    next.run(request).await
}

async fn forward_sample(state: State<ApiState>, request: Request) -> Response {
    if !matches!(*request.method(), Method::GET | Method::POST) {
        return StatusCode::METHOD_NOT_ALLOWED.into_response();
    }
    // Malformed or non-JSON input must never reach the generic file staging path.
    let (mut parts, body) = request.into_parts();
    let Ok(bytes) = to_bytes(body, 64 * 1024).await else {
        return StatusCode::PAYLOAD_TOO_LARGE.into_response();
    };
    if !bytes.is_empty() && serde_json::from_slice::<serde_json::Value>(&bytes).is_err() {
        return StatusCode::BAD_REQUEST.into_response();
    }
    // A sample request never needs the caller's cookies or deployment credentials.
    parts.headers.clear();
    if !bytes.is_empty() {
        parts
            .headers
            .insert(CONTENT_TYPE, HeaderValue::from_static("application/json"));
    }
    proxy::proxy_handler(state, Request::from_parts(parts, Body::from(bytes)))
        .await
        .into_response()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ipc::RuntimeConnection;
    use tower::ServiceExt;

    fn router() -> Router {
        build_demo_router(ApiState::with_runtime(
            Arc::new(RuntimeConnection::default()),
            Arc::new(security::GatewaySecurity::new("owner")),
        ))
    }

    fn request(method: &str, path: &str, token: &str, body: impl Into<Body>) -> Request {
        Request::builder()
            .method(method)
            .uri(path)
            .header(security::SESSION_TOKEN_HEADER, token)
            .body(body.into())
            .unwrap()
    }

    #[tokio::test]
    async fn demo_forwards_only_authenticated_sample_requests() {
        let app = router();
        let path = "/api/demo/overview";
        for token in ["", "other"] {
            let req = request("GET", "/api/demo/overview?session_token=owner", token, "");
            assert_eq!(
                app.clone().oneshot(req).await.unwrap().status(),
                StatusCode::UNAUTHORIZED
            );
        }
        let mut foreign = request("GET", path, "owner", "");
        foreign
            .headers_mut()
            .insert("origin", HeaderValue::from_static("https://example.com"));
        assert_eq!(
            app.clone().oneshot(foreign).await.unwrap().status(),
            StatusCode::FORBIDDEN
        );
        for method in ["GET", "POST"] {
            let req = request(method, path, "owner", "{}");
            let response = app.clone().oneshot(req).await.unwrap();
            // A disconnected worker proves the request reached the IPC proxy.
            assert_eq!(response.status(), StatusCode::SERVICE_UNAVAILABLE);
            assert_eq!(response.headers()["cache-control"], "private, no-store");
        }
    }

    #[tokio::test]
    async fn demo_has_no_native_routes_or_deployment_proxy() {
        let app = router();
        for (method, path) in [
            ("GET", "/api/health"),
            ("GET", "/api/server/info"),
            ("POST", "/api/auth/pair"),
            ("POST", "/api/auth/session"),
            ("GET", "/api/memory/overview"),
            ("GET", "/static/avatars/example.png"),
            ("GET", "/api/demo/../memory"),
            ("GET", "/api/demo/%2e%2e/memory"),
            ("GET", "/api/demo//memory"),
        ] {
            let req = request(method, path, "owner", "");
            assert_eq!(
                app.clone().oneshot(req).await.unwrap().status(),
                StatusCode::NOT_FOUND,
                "{path}"
            );
        }
    }

    #[tokio::test]
    async fn demo_rejects_file_staging_and_oversized_requests() {
        let app = router();
        for (method, body, status) in [
            ("POST", b"file".to_vec(), StatusCode::BAD_REQUEST),
            (
                "POST",
                vec![0; 64 * 1024 + 1],
                StatusCode::PAYLOAD_TOO_LARGE,
            ),
            ("PUT", b"{}".to_vec(), StatusCode::METHOD_NOT_ALLOWED),
            ("DELETE", vec![], StatusCode::METHOD_NOT_ALLOWED),
        ] {
            let req = request(method, "/api/demo/run", "owner", body);
            assert_eq!(app.clone().oneshot(req).await.unwrap().status(), status);
        }
    }
}
