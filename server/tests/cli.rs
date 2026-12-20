use std::{fs, path::PathBuf, process::Command};

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        let id = magi_gateway::api::security::generate_session_token();
        let root = std::env::temp_dir().join(format!("magi-cli-{}", &id[..12]));
        fs::create_dir_all(root.join("bundle/sidecar-dist")).unwrap();
        fs::write(
            root.join(if cfg!(windows) {
                "bundle/sidecar-dist/magi-backend.exe"
            } else {
                "bundle/sidecar-dist/magi-backend"
            }),
            b"fixture",
        )
        .unwrap();
        let plugin = root.join(if cfg!(windows) {
            "bundle/plugin-python/python.exe"
        } else {
            "bundle/plugin-python/bin/python"
        });
        fs::create_dir_all(plugin.parent().unwrap()).unwrap();
        fs::write(plugin, b"fixture").unwrap();
        Self(root)
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn demo_refuses_deployment_settings_and_relative_executables() {
    let fixture = Fixture::new();
    let data = fixture.0.join("deployment");
    for flag in [
        "--config",
        "--data-dir",
        "--bundle-root",
        "--development-root",
        "--port",
    ] {
        let result = Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args(["demo", "--worker"])
            .arg(&fixture.0)
            .arg(flag)
            .arg(if flag == "--port" {
                "5000"
            } else {
                data.to_str().unwrap()
            })
            .output()
            .unwrap();
        assert!(!result.status.success());
        assert!(
            String::from_utf8_lossy(&result.stderr).contains("does not accept deployment settings")
        );
        assert!(result.stdout.is_empty());
    }
    let result = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["demo", "--worker", "python"])
        .output()
        .unwrap();
    assert!(!result.status.success());
    assert!(String::from_utf8_lossy(&result.stderr).contains("must be absolute"));
    assert!(!data.exists());
}

#[cfg(unix)]
#[test]
fn demo_uses_a_private_worker_and_cleans_up_during_startup() {
    use std::{
        io::Write,
        os::unix::fs::PermissionsExt,
        process::Stdio,
        thread::sleep,
        time::{Duration, Instant},
    };

    for worker_failure in [false, true] {
        let fixture = Fixture::new();
        let script = fixture.0.join("worker");
        // A packaged-worker stand-in reports its isolated home outside that home.
        let checks = r#"#!/bin/sh
set -eu
test "$#" = 1
test "$1" = --demo-worker
test "$MAGI_HOME" = "$HOME"
test "$MAGI_HOME" = "$PWD"
test "$MAGI_HOME" = "$TMPDIR"
test "$MAGI_IPC_SOCKET" = "$MAGI_HOME/runtime/ipc.sock"
test -n "$MAGI_IPC_AUTH_TOKEN"
test -z "${PYTHONPATH-}${OPENAI_API_KEY-}${MAGI_EXTERNAL_BACKEND_SESSION_TOKEN-}"
echo "worker output is not a launch announcement"
echo "$MAGI_HOME" > "$0.receipt"
"#;
        let finish = if worker_failure {
            "exit 7"
        } else {
            "read line || echo done > \"$0.eof\""
        };
        fs::write(&script, format!("{checks}{finish}\n")).unwrap();
        fs::set_permissions(&script, fs::Permissions::from_mode(0o700)).unwrap();
        let mut child = Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args(["demo", "--worker"])
            .arg(&script)
            .env("HOME", &fixture.0)
            .env("MAGI_HOME", fixture.0.join("deployment"))
            .env("MAGI_EXTERNAL_BACKEND_SESSION_TOKEN", "private")
            .env("PYTHONPATH", "private")
            .env("OPENAI_API_KEY", "private")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let token = magi_gateway::api::security::generate_session_token();
        writeln!(
            child.stdin.as_mut().unwrap(),
            "{}",
            serde_json::json!({"session_token": token})
        )
        .unwrap();
        let receipt = script.with_extension("receipt");
        let deadline = Instant::now() + Duration::from_secs(15);
        while child.try_wait().unwrap().is_none() {
            if !worker_failure && receipt.is_file() {
                child.stdin.take();
            }
            if Instant::now() >= deadline {
                let _ = child.kill();
                let _ = child.wait();
                panic!("Demo did not stop after cancellation or startup failure");
            }
            sleep(Duration::from_millis(20));
        }
        let output = child.wait_with_output().unwrap();
        assert_eq!(output.status.success(), !worker_failure, "{output:?}");
        assert!(output.stdout.is_empty());
        assert_eq!(script.with_extension("eof").exists(), !worker_failure);
        assert!(!fixture.0.join("deployment").exists());
        let home = PathBuf::from(fs::read_to_string(receipt).unwrap().trim());
        assert!(home
            .file_name()
            .unwrap()
            .to_string_lossy()
            .starts_with("magi-demo-"));
        assert!(!home.exists());
    }
}

#[test]
fn run_rejects_an_active_lock_or_port_before_creating_runtime_data() {
    use std::{
        net::TcpListener,
        process::Stdio,
        time::{Duration, Instant},
    };
    for moved_lock in [false, true] {
        let fixture = Fixture::new();
        let data = fixture.0.join("data");
        let config_path = fixture.0.join("config.json");
        // Windows cannot rename a directory containing a locked file. Start
        // the unreachable owner at its separate location on every platform.
        let owner_data = if moved_lock {
            fixture.0.join("old-data")
        } else {
            data.clone()
        };
        let lease = magi_platform::instance::InstanceLease::runtime_owner(&owner_data).unwrap();
        let mut config = magi_service_contract::config::ServerConfig::for_bundle(
            &fixture.0.join("bundle"),
            data.clone(),
        );
        let occupied = if moved_lock {
            // The old owner keeps its lock, but the configured path no longer reaches it.
            Some(TcpListener::bind(("127.0.0.1", 0)).unwrap())
        } else {
            None
        };
        config.port = occupied
            .as_ref()
            .map(|l| l.local_addr().unwrap().port())
            .unwrap_or(0);
        fs::write(&config_path, serde_json::to_vec(&config).unwrap()).unwrap();
        let mut child = Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args(["run", "--config"])
            .arg(&config_path)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        // Allow the bounded OS inspection (5s) and management request (6s),
        // while still rejecting entry into the runtime's recovery loop.
        let deadline = Instant::now() + Duration::from_secs(15);
        let timely = loop {
            if child.try_wait().unwrap().is_some() {
                break true;
            }
            if Instant::now() >= deadline {
                let _ = child.kill();
                break false;
            }
            std::thread::sleep(Duration::from_millis(20));
        };
        let output = child.wait_with_output().unwrap();
        assert!(
            timely,
            "run did not finish bounded inspection: {}",
            String::from_utf8_lossy(&output.stderr)
        );
        assert!(!output.status.success());
        let error = String::from_utf8_lossy(&output.stderr);
        assert!(
            error.contains("does not restart an existing service"),
            "{error}"
        );
        assert!(error.contains("status --config"), "{error}");
        assert!(!error.contains("recovery will retry"));
        assert!(output.stdout.is_empty());
        assert!(!data.join("service").exists());
        assert!(!data.join("logs").exists());
        assert!(!data.join("runtime/worker.lock").exists());
        if moved_lock {
            assert!(!data.join("runtime").exists());
        }
        drop(lease);
    }
}

#[test]
fn packaged_init_uses_bundle_paths_and_refuses_overwriting_config() {
    let fixture = Fixture::new();
    let config = fixture.0.join("config/server.json");
    let data = fixture.0.join("data");
    let bundle = fixture.0.join("bundle");
    let args = [
        "init",
        "--config",
        config.to_str().unwrap(),
        "--data-dir",
        data.to_str().unwrap(),
        "--bundle-root",
        bundle.to_str().unwrap(),
        "--port",
        "19123",
    ];
    let result = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(args)
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    let original = fs::read(&config).unwrap();
    let parsed: serde_json::Value = serde_json::from_slice(&original).unwrap();
    assert_eq!(parsed["data_dir"], data.to_str().unwrap());
    assert_eq!(parsed["port"], 19123);
    assert_eq!(parsed["worker"]["python_path"], serde_json::json!([]));
    assert!(!String::from_utf8_lossy(&original).contains("development"));
    let repeated = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(args)
        .output()
        .unwrap();
    assert!(!repeated.status.success());
    assert_eq!(fs::read(&config).unwrap(), original);
    assert!(!data.exists());
    for command in ["show", "validate"] {
        let inspected = Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args(["config", command, "--config"])
            .arg(&config)
            .env_remove("HOME")
            .env_remove("USERPROFILE")
            .output()
            .unwrap();
        assert!(
            inspected.status.success(),
            "{}",
            String::from_utf8_lossy(&inspected.stderr)
        );
        assert!(!data.exists());
        assert_eq!(fs::read(&config).unwrap(), original);
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(
            fs::metadata(&config).unwrap().permissions().mode() & 0o777,
            0o600
        );
    }
}

#[test]
fn console_version_and_help_do_not_require_a_configuration() {
    let version = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .arg("--version")
        .output()
        .unwrap();
    assert!(version.status.success());
    assert!(String::from_utf8_lossy(&version.stdout).contains(env!("CARGO_PKG_VERSION")));
    assert!(String::from_utf8_lossy(&version.stdout).contains(&format!(
        "protocol {}",
        magi_service_contract::SERVER_PROTOCOL_VERSION
    )));
    let help = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .arg("--help")
        .output()
        .unwrap();
    assert!(help.status.success());
    assert!(String::from_utf8_lossy(&help.stdout).contains("--bundle-root"));
    assert!(String::from_utf8_lossy(&help.stdout).contains("--json"));
    assert!(String::from_utf8_lossy(&help.stdout).contains("--text"));
}

#[cfg(unix)]
#[test]
fn collector_hints_retain_the_packaged_executable_or_development_launcher() {
    use std::os::unix::fs::PermissionsExt;
    let fixture = Fixture::new();
    let worker = fixture.0.join("bundle/sidecar-dist/magi-backend");
    fs::write(&worker, "#!/bin/sh\nprintf '%s' \"$MAGI_CLI_LAUNCHER\"\n").unwrap();
    fs::set_permissions(&worker, fs::Permissions::from_mode(0o700)).unwrap();
    for launcher in [None, Some("/source checkout/scripts/dev-server.sh")] {
        let mut command = Command::new(env!("CARGO_BIN_EXE_magi-server"));
        command
            .args(["--bundle-root"])
            .arg(fixture.0.join("bundle"))
            .arg("--data-dir")
            .arg(fixture.0.join("data"))
            .args(["collect", "status"])
            .env_remove("MAGI_CLI_LAUNCHER");
        if let Some(value) = launcher {
            command.env("MAGI_CLI_LAUNCHER", value);
        }
        let result = command.output().unwrap();
        assert!(
            result.status.success(),
            "{}",
            String::from_utf8_lossy(&result.stderr)
        );
        let shown = String::from_utf8(result.stdout).unwrap();
        match launcher {
            Some(value) => assert_eq!(shown, value),
            None => assert_eq!(
                fs::canonicalize(shown).unwrap(),
                fs::canonicalize(env!("CARGO_BIN_EXE_magi-server")).unwrap()
            ),
        }
        assert!(!fixture.0.join("data").exists());
    }
}

#[test]
fn explicit_output_modes_cover_saved_config_logs_and_failures() {
    let fixture = Fixture::new();
    let path = fixture.0.join("config.json");
    let mut config = magi_service_contract::config::ServerConfig::for_bundle(
        &fixture.0.join("bundle"),
        fixture.0.join("data"),
    );
    config.port = 0;
    fs::write(&path, serde_json::to_vec(&config).unwrap()).unwrap();
    for args in [
        vec!["config", "show"],
        vec!["config", "validate"],
        vec!["config", "upgrade-check"],
        vec!["status"],
        vec!["logs"],
    ] {
        let json = Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args(&args)
            .args(["--json", "--config"])
            .arg(&path)
            .output()
            .unwrap();
        assert!(
            json.status.success(),
            "{args:?}: {}",
            String::from_utf8_lossy(&json.stderr)
        );
        assert!(
            serde_json::from_slice::<serde_json::Value>(&json.stdout).is_ok(),
            "{args:?}"
        );
        assert!(json.stderr.is_empty());
        let text = Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args(&args)
            .args(["--text", "--config"])
            .arg(&path)
            .env("TERM", "dumb")
            .output()
            .unwrap();
        assert!(text.status.success(), "{args:?}");
        assert!(serde_json::from_slice::<serde_json::Value>(&text.stdout).is_err());
        assert!(!config.data_dir.exists());
    }
    for args in [
        vec!["--json", "--text", "status"],
        vec!["--json", "connect"],
        vec!["--json", "configure"],
        vec!["--json", "logs", "--follow"],
    ] {
        let error = Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args(&args)
            .arg("--config")
            .arg(&path)
            .output()
            .unwrap();
        assert!(!error.status.success(), "{args:?}");
        assert!(error.stdout.is_empty());
        assert!(!config.data_dir.exists());
    }
    let error = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["stop", "--json", "--config"])
        .arg(fixture.0.join("missing.json"))
        .output()
        .unwrap();
    assert!(!error.status.success());
    assert!(error.stdout.is_empty());
    let value: serde_json::Value = serde_json::from_slice(&error.stderr).unwrap();
    assert_eq!(value["success"], false);
}

#[cfg(unix)]
#[test]
fn device_commands_render_text_or_json_without_extra_mutations() {
    use std::{
        io::{BufRead, BufReader, Write},
        os::unix::net::UnixListener,
    };
    let fixture = Fixture::new();
    let path = fixture.0.join("config.json");
    let config = magi_service_contract::config::ServerConfig::for_bundle(
        &fixture.0.join("bundle"),
        fixture.0.join("data"),
    );
    fs::create_dir_all(config.data_dir.join("runtime")).unwrap();
    fs::write(&path, serde_json::to_vec(&config).unwrap()).unwrap();
    for json in [false, true] {
        for (args, action, reply, title) in [
            (
                vec!["clients"],
                "clients",
                serde_json::json!([]),
                "No paired devices yet",
            ),
            (
                vec!["pair"],
                "pair",
                serde_json::json!({"pairing_token":"test-pairing-code", "expires_at_ms":123, "server_id":"test-server"}),
                "Desktop pairing code created",
            ),
            (
                vec!["revoke", "--client-id", "test-device"],
                "revoke",
                serde_json::Value::Null,
                "Device access revoked",
            ),
        ] {
            let socket = config.data_dir.join("runtime/manage.sock");
            let listener = UnixListener::bind(&socket).unwrap();
            let server = std::thread::spawn(move || {
                for expected in ["status", action] {
                    let (mut stream, _) = listener.accept().unwrap();
                    stream
                        .set_read_timeout(Some(std::time::Duration::from_secs(5)))
                        .unwrap();
                    let mut line = String::new();
                    BufReader::new(&mut stream).read_line(&mut line).unwrap();
                    assert_eq!(
                        serde_json::from_str::<serde_json::Value>(&line).unwrap()["command"],
                        expected
                    );
                    let data = if expected == "status" {
                        serde_json::json!({"service_ready":false, "protocol_version":magi_service_contract::SERVER_PROTOCOL_VERSION})
                    } else {
                        reply.clone()
                    };
                    writeln!(
                        stream,
                        "{}",
                        serde_json::json!({"success":true, "data":data})
                    )
                    .unwrap();
                }
            });
            let output = Command::new(env!("CARGO_BIN_EXE_magi-server"))
                .args(args)
                .arg(if json { "--json" } else { "--text" })
                .arg("--config")
                .arg(&path)
                .output()
                .unwrap();
            server.join().unwrap();
            fs::remove_file(socket).unwrap();
            assert!(
                output.status.success(),
                "{}",
                String::from_utf8_lossy(&output.stderr)
            );
            if json {
                assert!(serde_json::from_slice::<serde_json::Value>(&output.stdout).is_ok());
            } else {
                assert!(String::from_utf8_lossy(&output.stdout).contains(title));
            }
            assert!(output.stderr.is_empty());
        }
    }
}

#[test]
fn default_entry_refuses_noninteractive_input_without_creating_data() {
    let fixture = Fixture::new();
    let path = fixture.0.join("never-created.json");
    let result = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .arg("--config")
        .arg(&path)
        .output()
        .unwrap();
    assert!(!result.status.success());
    assert!(String::from_utf8_lossy(&result.stderr).contains("requires a terminal"));
    assert!(!path.exists());
}

#[test]
fn upgrade_check_is_read_only_and_configuration_edit_requires_a_terminal() {
    let fixture = Fixture::new();
    let config_path = fixture.0.join("config.json");
    let config = magi_service_contract::config::ServerConfig::for_bundle(
        &fixture.0.join("bundle"),
        fixture.0.join("data"),
    );
    let original = serde_json::to_vec(&config).unwrap();
    fs::write(&config_path, &original).unwrap();
    let check = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["config", "upgrade-check", "--config"])
        .arg(&config_path)
        .output()
        .unwrap();
    assert!(check.status.success());
    let result: serde_json::Value = serde_json::from_slice(&check.stdout).unwrap();
    let report = result["report"].as_str().unwrap();
    assert!(report.contains(config.data_dir.to_str().unwrap()));
    assert!(report.contains("does not verify a backup"));
    assert_eq!(result["read_only"], true);
    assert!(!config.data_dir.exists());
    let edit = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["config", "edit", "--config"])
        .arg(&config_path)
        .output()
        .unwrap();
    assert!(!edit.status.success());
    assert!(String::from_utf8_lossy(&edit.stderr).contains("requires a terminal"));
    assert_eq!(fs::read(config_path).unwrap(), original);
}

#[test]
fn explicit_commands_reject_invalid_or_misplaced_arguments() {
    for args in [
        vec!["revoke"],
        vec!["run", "--port", "1234"],
        vec!["init", "--port", "65536"],
        vec!["configure", "--api-key", "secret"],
        vec!["run", "--bootstrap-stdin", "--shutdown-on-stdin-close"],
    ] {
        assert!(!Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args(args)
            .output()
            .unwrap()
            .status
            .success());
    }
}

#[cfg(unix)]
#[test]
fn managed_output_captures_startup_failures_without_changing_console_output() {
    let fixture = Fixture::new();
    let config = fixture.0.join("missing.json");
    let log = fixture.0.join("logs/service.log");
    let result = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["run", "--config"])
        .arg(&config)
        .arg("--log-file")
        .arg(&log)
        .output()
        .unwrap();
    assert!(!result.status.success());
    assert!(result.stdout.is_empty());
    assert!(result.stderr.is_empty());
    assert!(!fs::read(&log).unwrap().is_empty());
    use std::os::unix::fs::PermissionsExt;
    assert_eq!(
        fs::metadata(log.parent().unwrap())
            .unwrap()
            .permissions()
            .mode()
            & 0o777,
        0o700,
    );
    // Every run owns log initialization, including restarts after a log cleanup.
    fs::remove_dir_all(log.parent().unwrap()).unwrap();
    let restarted = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["run", "--config"])
        .arg(&config)
        .arg("--log-file")
        .arg(&log)
        .output()
        .unwrap();
    assert!(!restarted.status.success());
    assert!(restarted.stderr.is_empty());
    assert!(!fs::read(&log).unwrap().is_empty());
    let console = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["run", "--config"])
        .arg(&config)
        .output()
        .unwrap();
    assert!(!console.status.success());
    assert!(!console.stderr.is_empty());

    let desktop = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["run", "--bootstrap-stdin", "--config"])
        .arg(&config)
        .arg("--log-file")
        .arg(fixture.0.join("desktop.log"))
        .output()
        .unwrap();
    assert!(!desktop.status.success());
    assert!(desktop.stderr.is_empty());
    assert!(!fs::read(fixture.0.join("desktop.log")).unwrap().is_empty());
}

#[test]
fn status_is_read_only_before_initialization() {
    let fixture = Fixture::new();
    let config = fixture.0.join("missing/server.json");
    let output = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["status", "--config"])
        .arg(&config)
        .output()
        .unwrap();
    assert!(output.status.success());
    let status: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(status["state"], "not_configured");
    assert!(!config.parent().unwrap().exists());
    let detailed = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["status", "--details", "--config"])
        .arg(&config)
        .output()
        .unwrap();
    assert!(detailed.status.success());
    let text = String::from_utf8_lossy(&detailed.stdout);
    assert!(text.contains("Magi Server - Not configured"));
    assert!(text.contains("Technical details"));
    assert!(!config.parent().unwrap().exists());
    assert!(!Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["status", "--details", "--json", "--config"])
        .arg(&config)
        .output()
        .unwrap()
        .status
        .success());
    for command in ["run", "pair", "clients", "logs"] {
        let output = Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args([command, "--config"])
            .arg(&config)
            .output()
            .unwrap();
        assert!(!output.status.success());
        assert!(
            String::from_utf8_lossy(&output.stderr).contains("No deployment configuration exists")
        );
        assert!(!config.parent().unwrap().exists());
    }
}

#[cfg(unix)]
#[test]
fn readiness_connection_failure_preserves_the_deployment_report() {
    use std::{
        io::{BufRead, BufReader, Write},
        os::unix::net::UnixListener,
    };
    let fixture = Fixture::new();
    let config_path = fixture.0.join("config.json");
    let data = fixture.0.join("data");
    fs::create_dir_all(data.join("runtime")).unwrap();
    fs::create_dir_all(data.join("service")).unwrap();
    fs::write(data.join("service/server.db"), []).unwrap();
    let config = magi_service_contract::config::ServerConfig::for_bundle(
        &fixture.0.join("bundle"),
        data.clone(),
    );
    fs::write(&config_path, serde_json::to_vec(&config).unwrap()).unwrap();
    let listener = UnixListener::bind(data.join("runtime/manage.sock")).unwrap();
    // Return the initial snapshot, then disappear before the Agent readiness check.
    let server = std::thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        drop(listener);
        let mut line = String::new();
        BufReader::new(&mut stream).read_line(&mut line).unwrap();
        assert_eq!(
            serde_json::from_str::<serde_json::Value>(&line).unwrap()["command"],
            "status"
        );
        writeln!(stream, "{}", serde_json::json!({"success":true,"data":{
            "server_id":uuid::Uuid::new_v4().to_string(),
            "protocol_version":magi_service_contract::SERVER_PROTOCOL_VERSION,
            "service_ready":true,"supervisor":{"phase":"ready"},"base_url":"http://127.0.0.1:19080/api"
        }})).unwrap();
    });
    let output = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["status", "--details", "--config"])
        .arg(config_path)
        .output()
        .unwrap();
    server.join().unwrap();
    assert!(output.status.success());
    let text = String::from_utf8_lossy(&output.stdout);
    assert!(text.contains("Magi Server - Needs attention"));
    assert!(text.contains("Could not check"));
    assert!(text.contains("Readiness error"));
    assert!(text.contains(data.to_str().unwrap()));
    assert!(!data.join("runtime/worker.lock").exists());
}

#[test]
fn management_commands_on_a_stopped_deployment_do_not_start_it() {
    let fixture = Fixture::new();
    let config_path = fixture.0.join("config.json");
    let mut config = magi_service_contract::config::ServerConfig::for_bundle(
        &fixture.0.join("bundle"),
        fixture.0.join("data"),
    );
    config.port = 0;
    fs::write(&config_path, serde_json::to_vec(&config).unwrap()).unwrap();
    for args in [
        vec!["pair"],
        vec!["clients"],
        vec!["revoke", "--client-id", "test"],
        vec!["configure", "--from-stdin"],
        vec!["collector-connections", "--plugin-id", "calendar"],
        vec![
            "pair-collector",
            "--connection-id",
            "test",
            "--source-type",
            "calendar",
        ],
        vec![
            "release-collector",
            "--connection-id",
            "test",
            "--source-type",
            "calendar",
        ],
    ] {
        let output = Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args(&args)
            .arg("--config")
            .arg(&config_path)
            .output()
            .unwrap();
        assert!(!output.status.success(), "{args:?}");
        let error = String::from_utf8_lossy(&output.stderr);
        assert!(
            error.contains("stopped") || error.contains("state could not be verified"),
            "{args:?}: {error}"
        );
        assert!(!config.data_dir.exists(), "{args:?}");
    }
    let output = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["status", "--config"])
        .arg(&config_path)
        .output()
        .unwrap();
    assert!(output.status.success());
    let status: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
    assert!(matches!(
        status["state"].as_str(),
        Some("stopped" | "unknown")
    ));
    assert!(!config.data_dir.exists());
}

#[test]
fn logs_are_bounded_and_do_not_start_services() {
    let fixture = Fixture::new();
    let config_path = fixture.0.join("config.json");
    let config = magi_service_contract::config::ServerConfig::for_bundle(
        &fixture.0.join("bundle"),
        fixture.0.join("data"),
    );
    fs::write(&config_path, serde_json::to_vec(&config).unwrap()).unwrap();
    let log = config.data_dir.join("logs/service.log");
    fs::create_dir_all(log.parent().unwrap()).unwrap();
    let mut content = "old line\n".repeat(8192);
    content.push_str("first recent\nsecond recent\nthird recent\n");
    fs::write(&log, content).unwrap();
    let output = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["logs", "--lines", "2", "--config"])
        .arg(&config_path)
        .output()
        .unwrap();
    assert!(output.status.success());
    assert_eq!(
        String::from_utf8(output.stdout).unwrap(),
        "second recent\nthird recent\n"
    );
    assert!(!config.data_dir.join("runtime").exists());
    for lines in ["0", "201"] {
        assert!(!Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args(["logs", "--lines", lines, "--config"])
            .arg(&config_path)
            .output()
            .unwrap()
            .status
            .success());
    }
    #[cfg(unix)]
    {
        fs::remove_file(&log).unwrap();
        std::os::unix::fs::symlink(&config_path, &log).unwrap();
        let output = Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args(["logs", "--config"])
            .arg(&config_path)
            .output()
            .unwrap();
        assert!(!output.status.success());
        assert!(output.stdout.is_empty());
    }
}

#[test]
fn backend_log_follow_reads_appends_and_rotation_without_a_runtime() {
    use std::{
        io::{BufRead, BufReader, Write},
        process::Stdio,
        time::Duration,
    };
    struct ReaderProcess(std::process::Child);
    impl Drop for ReaderProcess {
        fn drop(&mut self) {
            let _ = self.0.kill();
            let _ = self.0.wait();
        }
    }
    let fixture = Fixture::new();
    let config_path = fixture.0.join("config.json");
    let config = magi_service_contract::config::ServerConfig::for_bundle(
        &fixture.0.join("bundle"),
        fixture.0.join("data"),
    );
    fs::write(&config_path, serde_json::to_vec(&config).unwrap()).unwrap();
    let log = config.data_dir.join("logs/backend.log");
    let empty = Command::new(env!("CARGO_BIN_EXE_magi-server"))
        .args(["logs", "--source", "backend", "--config"])
        .arg(&config_path)
        .output()
        .unwrap();
    assert!(empty.status.success());
    assert!(!config.data_dir.exists());
    fs::create_dir_all(log.parent().unwrap()).unwrap();
    fs::write(&log, "initial\n").unwrap();
    let mut process = ReaderProcess(
        Command::new(env!("CARGO_BIN_EXE_magi-server"))
            .args(["logs", "--source", "backend", "--follow", "--config"])
            .arg(config_path)
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .unwrap(),
    );
    let output = process.0.stdout.take().unwrap();
    let (sender, receiver) = std::sync::mpsc::channel();
    let reader = std::thread::spawn(move || {
        for line in BufReader::new(output).lines() {
            if sender.send(line.unwrap()).is_err() {
                break;
            }
        }
    });
    assert_eq!(
        receiver.recv_timeout(Duration::from_secs(5)).unwrap(),
        "initial"
    );
    writeln!(
        fs::OpenOptions::new().append(true).open(&log).unwrap(),
        "appended"
    )
    .unwrap();
    assert_eq!(
        receiver.recv_timeout(Duration::from_secs(5)).unwrap(),
        "appended"
    );
    fs::rename(&log, log.with_extension("old")).unwrap();
    fs::write(&log, "rotated\n").unwrap();
    assert_eq!(
        receiver.recv_timeout(Duration::from_secs(5)).unwrap(),
        "rotated"
    );
    assert!(!config.data_dir.join("runtime").exists());
    drop(process);
    reader.join().unwrap();
}
