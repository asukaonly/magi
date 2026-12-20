use super::*;

#[test]
fn only_the_main_window_can_name_a_visit() {
    let id = Uuid::new_v4();
    assert_eq!(visit_key("main", &id.to_string()).unwrap(), id);
    assert!(visit_key("other", &id.to_string()).is_err());
    assert!(visit_key("main", "private/path").is_err());
}

#[test]
fn launch_arguments_contain_only_trusted_installation_paths() {
    use magi_service_contract::config::ServerConfig;
    let (binary, dev) = service_host::development_service(PathBuf::new()).unwrap();
    let cmd = demo_command(&binary, &dev.worker).unwrap();
    let args = cmd.get_args().collect::<Vec<_>>();
    assert_eq!(args.len(), 5);
    assert_eq!(args[0], "demo");
    assert_eq!(args[1], "--worker");
    assert_eq!(args[2], dev.worker.executable);
    assert_eq!(args[3], "--script");
    assert!(Path::new(args[4]).ends_with("backend/run_server.py"));
    let bundle = ServerConfig::for_bundle(Path::new("/bundle"), PathBuf::new());
    let cmd = demo_command(&binary, &bundle.worker).unwrap();
    let args = cmd.get_args().collect::<Vec<_>>();
    assert_eq!(args.len(), 3);
    assert_eq!(args[2], bundle.worker.executable);
}

#[test]
fn reordered_stops_do_not_start_cancelled_visits_or_retire_new_ones() {
    let visits = Visits::default();
    let old = Uuid::new_v4();
    assert!(visits.cancel(Some(old), false).is_none());
    assert!(visits.reserve(old).is_err());
    let current = visits.reserve(Uuid::new_v4()).unwrap();
    assert!(visits.reserve(Uuid::new_v4()).is_err());
    assert!(visits.cancel(Some(old), false).is_none());
    assert!(!current.cancelled.load(Ordering::Acquire));
    visits.shutdown();
    assert!(current.cancelled.load(Ordering::Acquire));
    assert!(visits.reserve(Uuid::new_v4()).is_err());
}

#[cfg(unix)]
mod pipes {
    use super::*;
    use std::thread;

    fn server(script: &str, root: &Path) -> Command {
        let mut cmd = Command::new("/bin/sh");
        cmd.arg("-c")
            .arg(format!(
                "read -r bootstrap || exit 1\n{script}\nread -r eof\n: > drained"
            ))
            .current_dir(root)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped());
        cmd
    }

    const READY: &str =
        r#"printf '{"baseUrl":"http://127.0.0.1:41923/api","serverPid":%s}\n' "$$""#;

    #[test]
    fn cancelled_start_releases_the_owner_pipe_before_reporting_cleanup() {
        let temp = tempfile::tempdir().unwrap();
        let visits = Visits::default();
        let id = Uuid::new_v4();
        let visit = visits.reserve(id).unwrap();
        let command = server(": > ready", temp.path());
        let launch = thread::spawn(move || visit.start(command));
        let started = Instant::now();
        while !temp.path().join("ready").exists() {
            assert!(started.elapsed() < Duration::from_secs(5));
            thread::sleep(Duration::from_millis(10));
        }
        visits.cancel(Some(id), false).unwrap().stop().unwrap();
        assert!(launch.join().unwrap().is_err());
        assert!(temp.path().join("drained").exists());
    }

    #[test]
    fn reload_and_shutdown_drain_the_correct_child_with_fresh_credentials() {
        let first = tempfile::tempdir().unwrap();
        let second = tempfile::tempdir().unwrap();
        let visits = Visits::default();
        let old = visits.reserve(Uuid::new_v4()).unwrap();
        let a = old.start(server(READY, first.path())).unwrap();
        visits.reload();
        let current = visits.reserve(Uuid::new_v4()).unwrap();
        let b = current.start(server(READY, second.path())).unwrap();
        assert_eq!(
            URL_SAFE_NO_PAD
                .decode(a.session_token.as_bytes())
                .unwrap()
                .len(),
            32
        );
        assert!(a.session_token != b.session_token);
        assert!(visits.cancel(Some(old.id), false).is_none());
        old.stop().unwrap();
        assert!(first.path().join("drained").exists());
        assert!(!second.path().join("drained").exists());
        visits.shutdown();
        assert!(second.path().join("drained").exists());
    }

    #[test]
    fn invalid_listeners_are_drained() {
        for script in [
            READY.replace("127.0.0.1", "localhost"),
            READY.replace("41923", "0"),
            READY.replace("$$", "0"),
        ] {
            let root = tempfile::tempdir().unwrap();
            let visits = Visits::default();
            let visit = visits.reserve(Uuid::new_v4()).unwrap();
            assert!(visit.start(server(&script, root.path())).is_err());
            assert!(root.path().join("drained").exists());
        }
    }

    #[test]
    fn unexpected_exit_is_reported_and_retry_is_safe() {
        let root = tempfile::tempdir().unwrap();
        let visits = Visits::default();
        let visit = visits.reserve(Uuid::new_v4()).unwrap();
        visit
            .start(server(&format!("{READY}\nexit 1"), root.path()))
            .unwrap();
        let cancelled = visits.cancel(Some(visit.id), false).unwrap();
        assert!(cancelled.stop().is_err());
        cancelled.stop().unwrap();
        assert!(visits.reserve(Uuid::new_v4()).is_ok());
    }
}

#[tokio::test]
#[ignore = "Requires a debug magi-server and the project's Python environment"]
async fn owned_sample_serves_authenticated_state_then_removes_storage() {
    let _ = rustls::crypto::ring::default_provider().install_default();
    #[cfg(unix)]
    let temp = tempfile::tempdir_in("/tmp").unwrap();
    #[cfg(not(unix))]
    let temp = tempfile::tempdir().unwrap();
    let visits = Visits::default();
    let visit = visits.reserve(Uuid::new_v4()).unwrap();
    let (binary, config) = service_host::development_service(PathBuf::new()).unwrap();
    let mut command = demo_command(&binary, &config.worker).unwrap();
    for key in ["TMPDIR", "TMP", "TEMP"] {
        command.env(key, temp.path());
    }
    let info = visit.start(command).unwrap();
    let session = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(15))
        .build()
        .unwrap();
    let url = format!("{}/demo/state", info.base_url);
    let unauthenticated = session.get(&url).send().await.unwrap();
    assert_eq!(unauthenticated.status(), 401);
    let state: serde_json::Value = session
        .get(&url)
        .header("x-magi-session-token", info.session_token)
        .send()
        .await
        .unwrap()
        .error_for_status()
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(state["days"].as_array().unwrap().len(), 90);
    assert_eq!(state["stories"].as_array().unwrap().len(), 6);
    assert!(temp.path().read_dir().unwrap().next().is_some());
    visits
        .cancel(Some(visit.id), false)
        .unwrap()
        .stop()
        .unwrap();
    assert!(temp.path().read_dir().unwrap().next().is_none());
    assert!(session.get(&url).send().await.is_err());
}
