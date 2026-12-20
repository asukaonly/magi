mod cli;
mod command_output;
mod console;
mod console_api;
mod console_connection;
mod console_deployment;
mod console_manager;
mod console_runtime;
mod console_secret;
mod deployment_status;
#[cfg(any(target_os = "macos", all(test, unix)))]
mod launchctl;
mod managed_output;
mod operator_command;
mod operator_logs;
mod operator_output;
mod operator_progress;
mod owner_status;
mod service_inspection;
mod service_install;
mod service_watch;
mod status_output;

use clap::Parser;
use magi_server_runtime::supervisor;
use magi_service_contract::OwnerBootstrap;
use std::io::{BufRead, IsTerminal, Read, Write};
use std::path::PathBuf;

fn main() {
    let mut output = None;
    let args = cli::Cli::parse();
    let json_errors = args.output.json;
    let guided = std::io::stderr().is_terminal()
        && matches!(
            args.command,
            None | Some(
                cli::Command::Configure { from_stdin: false }
                    | cli::Command::Connect
                    | cli::Command::Config {
                        action: cli::ConfigAction::Edit
                    }
            )
        );
    let outcome = cli::execute(args, &mut output);
    let failed = outcome.is_err();
    if let Err(error) = outcome {
        if json_errors {
            eprintln!("{}", serde_json::json!({"success":false, "message":error}));
        } else if !guided || cliclack::outro_cancel(&error).is_err() {
            eprintln!("{}", operator_output::Tone::Error.line(error));
        }
    }
    drop(output);
    if failed {
        std::process::exit(1);
    }
}

fn run(
    config_path: PathBuf,
    externally_owned: bool,
    shutdown_on_stdin_close: bool,
    log_file: Option<PathBuf>,
    format: operator_output::Format,
    output: &mut Option<managed_output::ManagedOutput>,
) -> Result<(), String> {
    if let Some(path) = log_file {
        *output = Some(
            managed_output::ManagedOutput::start(&path, !externally_owned)
                .map_err(|e| e.to_string())?,
        );
    }
    let config = cli::load_config(&config_path)?;
    if !externally_owned {
        deployment_status::require_stopped_for_run(&config_path, &config)?;
    }
    // Resolve process-wide runtime paths before creating any runtime threads.
    std::env::set_var("MAGI_HOME", &config.data_dir);
    let token = if externally_owned {
        Some(read_owner_token()?)
    } else {
        None
    };
    let mut builder = if externally_owned {
        tokio::runtime::Builder::new_multi_thread()
    } else {
        tokio::runtime::Builder::new_current_thread()
    };
    let runtime = builder.enable_all().build().map_err(|e| e.to_string())?;
    runtime.block_on(async move {
        let shutdown_rx = shutdown_receiver(externally_owned || shutdown_on_stdin_close);
        if !externally_owned {
            return service_watch::run(config, config_path, shutdown_rx, format).await;
        }
        let started_tx = started_sender();
        supervisor::run(config, token, shutdown_rx, started_tx).await
    })
}

fn run_demo(worker: PathBuf, script: Option<PathBuf>) -> Result<(), String> {
    if !worker.is_absolute() || script.as_ref().is_some_and(|path| !path.is_absolute()) {
        return Err("Demo worker and script paths must be absolute".into());
    }
    let token = read_owner_token()?;
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|error| error.to_string())?
        .block_on(async move {
            supervisor::demo::run(
                worker,
                script,
                token,
                shutdown_receiver(true),
                started_sender(),
            )
            .await
        })
}

fn read_owner_token() -> Result<String, String> {
    let mut line = String::new();
    std::io::stdin()
        .lock()
        .take(8193)
        .read_line(&mut line)
        .map_err(|e| e.to_string())?;
    if line.len() > 8192 {
        return Err("Owner bootstrap exceeds size limit".into());
    }
    let bootstrap: OwnerBootstrap =
        serde_json::from_str(&line).map_err(|_| "Invalid owner bootstrap")?;
    if bootstrap.session_token.len() < 32 {
        return Err("Owner bootstrap credential is too short".into());
    }

    Ok(bootstrap.session_token)
}

fn shutdown_receiver(monitor_stdin: bool) -> tokio::sync::watch::Receiver<bool> {
    let (shutdown_tx, shutdown_rx) = tokio::sync::watch::channel(false);
    if monitor_stdin {
        let parent_lost = shutdown_tx.clone();
        std::thread::spawn(move || {
            let mut byte = [0u8; 1];
            let _ = std::io::stdin().read(&mut byte);
            parent_lost.send_replace(true);
        });
    }
    tokio::spawn(async move {
        #[cfg(unix)]
        {
            match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
                Ok(mut terminate) => {
                    tokio::select! {
                        _ = tokio::signal::ctrl_c() => {},
                        _ = terminate.recv() => {},
                    }
                }
                Err(_) => {
                    let _ = tokio::signal::ctrl_c().await;
                }
            }
        }
        #[cfg(not(unix))]
        {
            let _ = tokio::signal::ctrl_c().await;
        }
        shutdown_tx.send_replace(true);
    });

    shutdown_rx
}

fn started_sender() -> tokio::sync::oneshot::Sender<magi_service_contract::StartedServer> {
    let (started_tx, started_rx) =
        tokio::sync::oneshot::channel::<magi_service_contract::StartedServer>();
    tokio::spawn(async move {
        if let Ok(info) = started_rx.await {
            if let Ok(json) = serde_json::to_string(&info) {
                println!("{json}");
                let _ = std::io::stdout().flush();
            }
        }
    });

    started_tx
}
