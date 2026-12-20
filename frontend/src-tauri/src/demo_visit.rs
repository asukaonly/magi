//! A sample visit owns one disposable server. No deployment, profile or monitor participates.

use crate::service_host;
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use magi_service_contract::config::WorkerLaunch;
use serde::Serialize;
use std::{
    collections::VecDeque,
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
    time::{Duration, Instant},
};
use tauri::{Manager, State, WebviewWindow};
use uuid::Uuid;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DemoConnection {
    base_url: String,
    session_token: String,
}

#[derive(Default)]
pub struct Visits(Mutex<Registry>);

#[derive(Default)]
struct Registry {
    current: Option<Arc<Visit>>,
    retired: VecDeque<Uuid>,
    closed: bool,
}

struct Visit {
    id: Uuid,
    cancelled: AtomicBool,
    child: Mutex<Option<Child>>,
}

impl Visits {
    fn reserve(&self, id: Uuid) -> Result<Arc<Visit>, String> {
        let mut registry = self.0.lock().map_err(|_| "Sample registry unavailable")?;
        if registry.closed || registry.retired.contains(&id) {
            return Err("Sample visit expired".into());
        }
        if registry
            .current
            .as_ref()
            .is_some_and(|v| !v.cancelled.load(Ordering::Acquire))
        {
            return Err("Sample visit already open".into());
        }
        let visit = Arc::new(Visit {
            id,
            cancelled: AtomicBool::new(false),
            child: Mutex::new(None),
        });
        registry.current = Some(visit.clone());
        Ok(visit)
    }

    // The registry lock is independent of the process lock, so cancellation can
    // interrupt a pending handshake. A stop can even arrive before its start.
    fn cancel(&self, id: Option<Uuid>, shutdown: bool) -> Option<Arc<Visit>> {
        let mut registry = self.0.lock().unwrap_or_else(|e| e.into_inner());
        registry.closed |= shutdown;
        let id = id.or_else(|| registry.current.as_ref().map(|v| v.id))?;
        if !registry.retired.contains(&id) {
            registry.retired.push_front(id);
            registry.retired.truncate(32);
        }
        let visit = registry.current.as_ref().filter(|v| v.id == id)?;
        visit.cancelled.store(true, Ordering::Release);
        Some(visit.clone())
    }

    pub fn reload(&self) {
        if let Some(visit) = self.cancel(None, false) {
            tauri::async_runtime::spawn_blocking(move || visit.cleanup());
        }
    }

    pub fn shutdown(&self) {
        if let Some(visit) = self.cancel(None, true) {
            visit.cleanup();
        }
    }
}

fn demo_command(binary: &Path, worker: &WorkerLaunch) -> Result<Command, String> {
    let mut command = Command::new(binary);
    command
        .arg("demo")
        .arg("--worker")
        .arg(&worker.executable)
        .env_clear()
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    for key in ["TMPDIR", "TEMP", "TMP", "SystemRoot"] {
        if let Some(value) = std::env::var_os(key) {
            command.env(key, value);
        }
    }
    match worker.args.as_slice() {
        [] => {}
        [script] => {
            command.arg("--script").arg(script);
        }
        _ => return Err("Unsupported sample worker layout".into()),
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    Ok(command)
}

impl Visit {
    fn start(&self, mut command: Command) -> Result<DemoConnection, String> {
        let result = self.launch(&mut command);
        if result.is_err() {
            self.cancelled.store(true, Ordering::Release);
            self.cleanup();
        }
        result
    }

    fn launch(&self, command: &mut Command) -> Result<DemoConnection, String> {
        let mut slot = self
            .child
            .lock()
            .map_err(|_| "Sample process unavailable")?;
        if self.cancelled.load(Ordering::Acquire) {
            return Err("Sample visit cancelled".into());
        }
        let mut bytes = [0u8; 32];
        rustls::crypto::ring::default_provider()
            .secure_random
            .fill(&mut bytes)
            .map_err(|_| "Could not create sample credential")?;
        let session_token = URL_SAFE_NO_PAD.encode(bytes);
        let child = slot.insert(
            command
                .spawn()
                .map_err(|_| "Could not start sample server")?,
        );
        let pid = child.id();
        let info = service_host::receive_listener(
            child.stdin.as_mut().ok_or("Missing sample owner pipe")?,
            child.stdout.take().ok_or("Missing sample listener pipe")?,
            &session_token,
            pid,
            Duration::from_secs(125),
            &self.cancelled,
        )?;
        let port = info
            .base_url
            .strip_prefix("http://127.0.0.1:")
            .and_then(|s| s.strip_suffix("/api"))
            .and_then(|s| s.parse::<u16>().ok())
            .filter(|p| *p != 0)
            .ok_or("Invalid sample listener")?;
        if info.base_url != format!("http://127.0.0.1:{port}/api")
            || self.cancelled.load(Ordering::Acquire)
        {
            return Err("Sample listener unavailable".into());
        }
        Ok(DemoConnection {
            base_url: info.base_url,
            session_token,
        })
    }

    fn stop(&self) -> Result<(), String> {
        let mut slot = self.child.lock().unwrap_or_else(|e| e.into_inner());
        let Some(child) = slot.as_mut() else {
            return Ok(());
        };
        // Closing stdin lets the supervisor drain the worker and remove its
        // private directory. Keep the handle on wait failure so stop can retry.
        drop(child.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(12);
        loop {
            if let Some(status) = child
                .try_wait()
                .map_err(|_| "Could not wait for sample server")?
            {
                *slot = None;
                return if status.success() {
                    Ok(())
                } else {
                    Err("Sample server exited abnormally".into())
                };
            }
            if Instant::now() >= deadline {
                return Err("Sample cleanup timed out".into());
            }
            std::thread::sleep(Duration::from_millis(30));
        }
    }

    fn cleanup(&self) {
        if let Err(error) = self.stop() {
            log::warn!("Failed to close sample visit: {error}");
        }
    }
}

impl Drop for Visit {
    fn drop(&mut self) {
        let slot = self.child.get_mut().unwrap_or_else(|e| e.into_inner());
        if let Some(mut child) = slot.take() {
            // Last resort after a failed graceful drain. Never signal an external PID.
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

fn visit_key(label: &str, visit_id: &str) -> Result<Uuid, String> {
    if label != "main" {
        return Err("Sample visits require the main window".into());
    }
    Uuid::parse_str(visit_id).map_err(|_| "Invalid sample visit ID".into())
}

#[tauri::command]
pub async fn start_demo_visit(
    window: WebviewWindow,
    visits: State<'_, Visits>,
    visit_id: String,
) -> Result<DemoConnection, String> {
    let id = visit_key(window.label(), &visit_id)?;
    // Only use the installation's executable paths. The supervisor creates its own home.
    let (binary, config) = service_host::installed_service(window.app_handle(), PathBuf::new())?;
    let command = demo_command(&binary, &config.worker)?;
    let visit = visits.reserve(id)?;
    tauri::async_runtime::spawn_blocking(move || visit.start(command))
        .await
        .map_err(|_| "Sample launch interrupted".to_owned())?
}

#[tauri::command]
pub async fn stop_demo_visit(
    window: WebviewWindow,
    visits: State<'_, Visits>,
    visit_id: String,
) -> Result<(), String> {
    let id = visit_key(window.label(), &visit_id)?;
    let Some(visit) = visits.cancel(Some(id), false) else {
        return Ok(());
    };
    tauri::async_runtime::spawn_blocking(move || visit.stop())
        .await
        .map_err(|_| "Sample cleanup interrupted".to_owned())?
}

#[cfg(test)]
mod tests;
