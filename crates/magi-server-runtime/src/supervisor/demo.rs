//! A single-use onboarding service, without deployment, pairing or restart state.

use super::{ipc_address, WorkerProcess};
use magi_gateway::{api, ipc::IpcClient};
use magi_platform::private_data::protect_private_directory;
use magi_service_contract::StartedServer;
use std::{
    path::{Path, PathBuf},
    process::Stdio,
    sync::Arc,
    time::Duration,
};
use tokio::{
    net::TcpListener,
    process::Command,
    sync::{oneshot, watch},
    time::{sleep, timeout},
};

const STARTUP: Duration = Duration::from_secs(120);
const DRAIN: Duration = Duration::from_secs(5);

/// Open a new, privately owned root for each invocation. Never adopt an existing home.
fn temporary_home() -> Result<tempfile::TempDir, String> {
    let mut builder = tempfile::Builder::new();
    builder.prefix("magi-demo-").rand_bytes(12);
    let base = std::env::temp_dir();
    #[cfg(unix)]
    let base = {
        use std::os::unix::fs::PermissionsExt;
        builder.permissions(std::fs::Permissions::from_mode(0o700));
        let canonical = base.canonicalize().map_err(|e| e.to_string())?;
        // Leave space for the random directory and the Unix socket filename.
        if canonical.as_os_str().len() + "/magi-demo-XXXXXXXXXXXX/runtime/ipc.sock".len() > 100 {
            Path::new("/tmp")
                .canonicalize()
                .map_err(|e| e.to_string())?
        } else {
            canonical
        }
    };
    let home = builder.tempdir_in(base).map_err(|e| e.to_string())?;
    protect_private_directory(home.path())?;
    protect_private_directory(&home.path().join("runtime"))?;
    Ok(home)
}

fn worker_command(
    executable: &Path,
    script: Option<&Path>,
    root: &Path,
    socket: &str,
    ipc_token: &str,
) -> Command {
    let mut cmd = Command::new(executable);
    if let Some(script) = script {
        cmd.args(["-I", "-B"]).arg(script);
    }
    cmd.arg("--demo-worker")
        .current_dir(root)
        .env_clear()
        .env("MAGI_HOME", root)
        .env("MAGI_IPC_SOCKET", socket)
        .env("MAGI_IPC_AUTH_TOKEN", ipc_token)
        .env("MAGI_SERVER_PARENT_PID", std::process::id().to_string())
        .env("HF_HUB_OFFLINE", "1")
        .env("TRANSFORMERS_OFFLINE", "1")
        .env("LANG", "en_US.UTF-8")
        .stdout(Stdio::null());
    for key in [
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "TMP",
        "TEMP",
        "TMPDIR",
    ] {
        cmd.env(key, root);
    }
    #[cfg(windows)]
    if let Some(system) = std::env::var_os("SystemRoot") {
        cmd.env("SystemRoot", system);
    }
    cmd
}

/// A sample worker is never restarted into a normal runtime or a different session.
pub async fn run(
    executable: PathBuf,
    script: Option<PathBuf>,
    owner_token: String,
    mut shutdown: watch::Receiver<bool>,
    started: oneshot::Sender<StartedServer>,
) -> Result<(), String> {
    if owner_token.len() < 32 || !owner_token.bytes().all(|byte| byte.is_ascii_graphic()) {
        return Err("Invalid demo owner credential".into());
    }
    let home = temporary_home()?;
    let socket = ipc_address(&home.path().join("runtime/ipc.sock"))?;
    let ipc_token = api::security::generate_session_token();
    let command = worker_command(
        &executable,
        script.as_deref(),
        home.path(),
        &socket,
        &ipc_token,
    );
    let mut worker = WorkerProcess::launch(command, DRAIN.as_secs(), None)?;
    // Child::wait closes stdin on entry. Keep the lifetime pipe until shutdown.
    let lifetime = worker.child.stdin.take();
    let marker = home.path().join("runtime/demo.ready");
    let pid = worker.pid;
    let result = tokio::select! {
        biased;
        _ = shutdown.wait_for(|stop| *stop) => Ok(()),
        status = worker.child.wait() => match status {
            Ok(exit) => Err(format!("Demo worker exited ({exit})")),
            Err(error) => Err(format!("Failed to wait for demo worker: {error}")),
        },
        result = serve(&marker, pid, &socket, &ipc_token, owner_token, started) => result,
    };
    drop(lifetime);
    worker.stop(DRAIN).await;
    home.close()
        .map_err(|e| format!("Failed to remove private demo storage: {e}"))?;
    result
}

// Axum connections may outlive the listener, including during a client upload.
// Disconnect before closing the lifetime pipe so the worker can drain its IPC server.
struct VisitConnection(Arc<IpcClient>);

impl Drop for VisitConnection {
    fn drop(&mut self) {
        self.0.disconnect();
    }
}

async fn serve(
    marker: &Path,
    pid: u32,
    socket: &str,
    ipc_token: &str,
    owner_token: String,
    started: oneshot::Sender<StartedServer>,
) -> Result<(), String> {
    let (ipc, mut events) = timeout(STARTUP, async {
        while std::fs::read_to_string(marker)
            .ok()
            .and_then(|value| value.trim().parse::<u32>().ok())
            != Some(pid)
        {
            sleep(Duration::from_millis(30)).await;
        }
        IpcClient::connect(socket, ipc_token).await
    })
    .await
    .map_err(|_| "Demo worker startup timed out")??;
    let visit = VisitConnection(Arc::new(ipc));
    let listener = TcpListener::bind(("127.0.0.1", 0))
        .await
        .map_err(|e| e.to_string())?;
    let address = listener.local_addr().map_err(|e| e.to_string())?;
    let state = api::state::ApiState::new(
        Arc::clone(&visit.0),
        Arc::new(api::security::GatewaySecurity::new(owner_token)),
    );
    let router = api::build_demo_router(state);
    started
        .send(StartedServer {
            base_url: format!("http://{address}/api"),
            server_pid: std::process::id(),
        })
        .map_err(|_| "Demo launch cancelled")?;
    tokio::select! {
        result = magi_gateway::axum::serve(listener, router) => result.map_err(|e| e.to_string()),
        _ = async { while events.recv().await.is_some() {} } => Err("Demo worker disconnected".into()),
    }
}
