use std::time::Duration;

use reqwest::{Client, Method};
use serde::{de::DeserializeOwned, Deserialize};
use serde_json::{json, Value};
use url::Url;

const TOKEN_HEADER: &str = "x-magi-session-token";
const MAX_RESPONSE_BYTES: usize = 256 * 1024;

#[derive(Clone, Debug)]
pub struct CenterError {
    message: String,
    network_unavailable: bool,
}

impl CenterError {
    pub fn permits_offline(&self) -> bool {
        self.network_unavailable
    }
    fn transport(error: reqwest::Error) -> Self {
        let mut source: Option<&(dyn std::error::Error + 'static)> = Some(&error);
        while let Some(current) = source {
            if current.downcast_ref::<rustls::Error>().is_some()
                || current
                    .downcast_ref::<std::io::Error>()
                    .is_some_and(|error| {
                        matches!(
                            error.kind(),
                            std::io::ErrorKind::InvalidData | std::io::ErrorKind::PermissionDenied
                        )
                    })
            {
                return "Center secure connection validation failed".into();
            }
            // io::Error::source skips its boxed error itself; inspect get_ref as well so
            // a nested TLS InvalidData/certificate failure cannot look like a TCP outage.
            source = current
                .downcast_ref::<std::io::Error>()
                .and_then(|error| error.get_ref())
                .map(|error| error as &(dyn std::error::Error + 'static))
                .or_else(|| current.source());
        }
        if error.is_connect() || error.is_timeout() {
            Self {
                message: "center_network_unavailable".into(),
                network_unavailable: true,
            }
        } else {
            "Center returned an invalid transport response".into()
        }
    }
}

impl From<String> for CenterError {
    fn from(message: String) -> Self {
        Self {
            message,
            network_unavailable: false,
        }
    }
}
impl From<&str> for CenterError {
    fn from(message: &str) -> Self {
        message.to_owned().into()
    }
}
impl std::fmt::Display for CenterError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        self.message.fmt(formatter)
    }
}
impl std::error::Error for CenterError {}
impl From<CenterError> for String {
    fn from(error: CenterError) -> Self {
        error.message
    }
}

#[derive(Deserialize)]
pub struct ClientGrant {
    pub server_id: String,
    pub client_id: String,
    pub client_credential: String,
}

#[derive(Clone, Deserialize, serde::Serialize)]
pub struct AccessSession {
    pub server_id: String,
    pub client_id: String,
    pub access_token: String,
    pub expires_at_ms: i64,
}

#[derive(Deserialize)]
pub struct ServerInfo {
    pub server_id: String,
    pub protocol_version: u32,
    pub service_ready: bool,
    pub maintenance: MaintenanceInfo,
}

#[derive(Deserialize)]
pub struct MaintenanceInfo {
    pub data_epoch: String,
    pub content_epoch: String,
    pub phase: String,
}

#[derive(Deserialize)]
struct Envelope<T> {
    success: bool,
    data: T,
}

pub fn normalize_remote_url(raw: &str) -> Result<String, String> {
    let mut url = Url::parse(raw.trim()).map_err(|_| "Enter a valid center address")?;
    // Pin the same-machine alias to the gateway's literal bind address, without DNS.
    if url.scheme() == "http" && url.host_str() == Some("localhost") {
        url.set_host(Some("127.0.0.1"))
            .map_err(|_| "Invalid loopback center address")?;
    }
    let loopback_http = url.scheme() == "http" && url.host_str() == Some("127.0.0.1");
    if (url.scheme() != "https" && !loopback_http)
        || url.host_str().is_none()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.query().is_some()
        || url.fragment().is_some()
        || !matches!(url.path(), "" | "/" | "/api" | "/api/")
    {
        return Err(
            "Center address must use HTTPS or HTTP on 127.0.0.1/localhost, with no credentials, query or extra path".into(),
        );
    }
    Ok(format!("{}/api", url.origin().ascii_serialization()))
}

pub struct CenterClient {
    http: Client,
    base_url: String,
}

pub struct DeliveryFailure {
    pub code: &'static str,
    pub permanent: bool,
    pub retry_after_ms: Option<i64>,
}

impl CenterClient {
    pub fn local(base_url: &str) -> Result<Self, String> {
        initialize_tls();
        let url = Url::parse(base_url).map_err(|_| "Invalid local service address")?;
        if url.scheme() != "http"
            || url.host_str() != Some("127.0.0.1")
            || url.port().is_none()
            || url.path() != "/api"
            || !url.username().is_empty()
            || url.password().is_some()
            || url.query().is_some()
            || url.fragment().is_some()
        {
            return Err("Invalid local service address".into());
        }
        let http = Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_secs(10))
            .build()
            .map_err(|_| "Could not initialize local service connection")?;
        Ok(Self {
            http,
            base_url: base_url.into(),
        })
    }

    pub fn remote(base_url: &str) -> Result<Self, String> {
        initialize_tls();
        let base_url = normalize_remote_url(base_url)?;
        let builder = Client::builder();
        let builder = if base_url.starts_with("http://") {
            // A loopback credential must never be sent to an environment/system proxy.
            builder.no_proxy()
        } else {
            builder.https_only(true)
        };
        let http = builder
            .redirect(reqwest::redirect::Policy::none())
            .connect_timeout(Duration::from_secs(10))
            .timeout(Duration::from_secs(20))
            .build()
            .map_err(|_| "Could not initialize the secure connection")?;
        Ok(Self { http, base_url })
    }

    pub async fn pair(&self, token: &str, name: &str) -> Result<ClientGrant, CenterError> {
        if token.len() != 64 || !token.bytes().all(|byte| byte.is_ascii_hexdigit()) {
            return Err("invalid_pairing_format".into());
        }
        self.request(Method::POST, "auth/pair", token, Some(json!({"name":name})))
            .await
    }

    pub async fn renew(&self, credential: &str) -> Result<AccessSession, CenterError> {
        self.request(Method::POST, "auth/session", credential, None)
            .await
    }

    pub async fn info(&self, access: &str) -> Result<ServerInfo, CenterError> {
        let info: ServerInfo = self
            .request(Method::GET, "server/info", access, None)
            .await?;
        if info.protocol_version != magi_service_contract::SERVER_PROTOCOL_VERSION {
            return Err("Center protocol is unsupported; update the client or center".into());
        }
        Ok(info)
    }

    pub async fn deliver(
        &self,
        access: &str,
        batch: &magi_service_contract::delivery::DeliveryBatch,
    ) -> Result<magi_service_contract::delivery::DeliveryReceipt, DeliveryFailure> {
        let interrupted = || DeliveryFailure {
            code: "connection_unavailable",
            permanent: false,
            retry_after_ms: None,
        };
        let mut response = self
            .http
            .post(format!("{}/delivery/events", self.base_url))
            .header(TOKEN_HEADER, access)
            .json(batch)
            .send()
            .await
            .map_err(|_| interrupted())?;
        let status = response.status();
        if !status.is_success() {
            let code = match status.as_u16() {
                401 | 403 => "authorization_required",
                409 => "scope_changed",
                404 => "delivery_unsupported",
                413 | 422 | 400 => "invalid_event",
                429 => "server_busy",
                _ => "service_unavailable",
            };
            return Err(DeliveryFailure {
                code,
                permanent: matches!(status.as_u16(), 400 | 404 | 413 | 422),
                retry_after_ms: response
                    .headers()
                    .get("retry-after")
                    .and_then(|v| v.to_str().ok())
                    .and_then(|v| v.parse::<i64>().ok())
                    .map(|v| v.saturating_mul(1000)),
            });
        }
        let mut bytes = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(|_| interrupted())? {
            if bytes.len() + chunk.len() > MAX_RESPONSE_BYTES {
                return Err(interrupted());
            }
            bytes.extend_from_slice(&chunk);
        }
        serde_json::from_slice(&bytes).map_err(|_| DeliveryFailure {
            code: "invalid_receipt",
            permanent: false,
            retry_after_ms: None,
        })
    }

    async fn request<T: DeserializeOwned>(
        &self,
        method: Method,
        path: &str,
        token: &str,
        body: Option<Value>,
    ) -> Result<T, CenterError> {
        let bytes = self
            .request_bytes(method, path, token, body, MAX_RESPONSE_BYTES)
            .await?;
        let envelope: Envelope<T> =
            serde_json::from_slice(&bytes).map_err(|_| "Center returned an invalid response")?;
        if !envelope.success {
            return Err("Center request was rejected".into());
        }
        Ok(envelope.data)
    }

    pub async fn file_output<T: DeserializeOwned>(
        &self,
        path: &str,
        token: &str,
    ) -> Result<T, CenterError> {
        let bytes = self
            .request_bytes(Method::GET, path, token, None, 2 * 1024 * 1024)
            .await?;
        serde_json::from_slice(&bytes)
            .map_err(|_| "Center returned invalid file output metadata".into())
    }

    async fn request_bytes(
        &self,
        method: Method,
        path: &str,
        token: &str,
        body: Option<Value>,
        max_bytes: usize,
    ) -> Result<Vec<u8>, CenterError> {
        if token.is_empty() || token.len() > 256 {
            return Err("Center credential is invalid".into());
        }
        let mut request = self
            .http
            .request(method, format!("{}/{path}", self.base_url))
            .header(TOKEN_HEADER, token);
        if let Some(body) = body {
            request = request.json(&body);
        }
        let mut response = request.send().await.map_err(CenterError::transport)?;
        let status = response.status();
        let mut bytes = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(|error| {
            if status.is_success() {
                CenterError::transport(error)
            } else {
                response_error_code(status.as_u16(), &[]).into()
            }
        })? {
            if bytes.len() + chunk.len() > max_bytes {
                return Err("Center response exceeds the size limit".into());
            }
            bytes.extend_from_slice(&chunk);
        }
        if !status.is_success() {
            // Preserve known protocol codes without exposing remote response text or credentials.
            let code = response_error_code(status.as_u16(), &bytes);
            log::warn!("Center request rejected (path={path}, status={status}, code={code})");
            return Err(code.into());
        }
        Ok(bytes)
    }
}

fn response_error_code(status: u16, bytes: &[u8]) -> &'static str {
    #[derive(Deserialize)]
    struct Failure {
        error_code: String,
    }
    let failure = serde_json::from_slice::<Failure>(bytes).ok();
    match (
        status,
        failure.as_ref().map(|value| value.error_code.as_str()),
    ) {
        (401, Some("invalid_pairing_grant")) => "invalid_pairing_grant",
        (401, Some("invalid_client_credential")) => "invalid_client_credential",
        (401, Some("client_auth_required")) => "client_auth_required",
        (403, Some("origin_not_allowed")) => "origin_not_allowed",
        (401 | 403, _) => "center_authorization_rejected",
        (429, _) => "auth_busy",
        _ => "Center connection request failed",
    }
}

fn initialize_tls() {
    static INITIALIZED: std::sync::Once = std::sync::Once::new();
    INITIALIZED.call_once(|| {
        let _ = rustls::crypto::ring::default_provider().install_default();
    });
}

#[cfg(test)]
mod tests;
