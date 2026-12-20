//! Explicit automation commands and the interactive default entry point.

use crate::{
    command_output,
    operator_output::{next_step, Format, Options, Tone},
};
use clap::{Args, Parser, Subcommand};
use magi_service_contract::config::ServerConfig;
use std::{
    io::Write,
    path::{Path, PathBuf},
};

#[derive(Parser)]
#[command(name = "magi-server", version = version(), about = "Magi Server — run without a command to set up or manage this deployment")]
pub struct Cli {
    /// Deployment configuration (default: ~/.config/magi-server/server.json).
    #[arg(long, global = true)]
    pub config: Option<PathBuf>,
    #[command(flatten)]
    pub output: Options,
    #[command(flatten)]
    pub init: InitOptions,
    #[command(subcommand)]
    pub command: Option<Command>,
}

#[derive(Args, Default)]
pub struct InitOptions {
    /// Dedicated data directory, only when creating a deployment.
    #[arg(long, global = true)]
    pub data_dir: Option<PathBuf>,
    /// Loopback port, only for a new deployment (0 selects an available port).
    #[arg(long, global = true)]
    pub port: Option<u16>,
    /// Source checkout containing the development Python environment.
    #[arg(long, global = true, conflicts_with = "bundle_root")]
    pub development_root: Option<PathBuf>,
    /// Permanent directory containing the packaged server and Python runtime.
    #[arg(long, global = true)]
    pub bundle_root: Option<PathBuf>,
}

impl InitOptions {
    pub fn supplied(&self) -> bool {
        self.data_dir.is_some()
            || self.port.is_some()
            || self.development_root.is_some()
            || self.bundle_root.is_some()
    }
}

#[derive(Subcommand)]
pub enum Command {
    #[cfg(unix)]
    #[command(hide = true)]
    WorkerGuardian {
        #[arg(long, value_parser = clap::value_parser!(u64).range(1..=60))]
        drain_secs: u64,
    },
    /// Run a temporary offline sample for an owner connected via stdin.
    Demo {
        /// Absolute path to the bundled worker, or Python for a source checkout.
        #[arg(long)]
        worker: PathBuf,
        /// Absolute path to backend/run_server.py in a source checkout.
        #[arg(long)]
        script: Option<PathBuf>,
    },
    /// Create deployment configuration without prompts; does not start the service.
    Init,
    /// Run in the foreground without prompts. Ctrl+C stops the owned service.
    Run {
        #[arg(long, hide = true, conflicts_with = "shutdown_on_stdin_close")]
        bootstrap_stdin: bool,
        #[arg(long, hide = true)]
        shutdown_on_stdin_close: bool,
        #[arg(long)]
        log_file: Option<PathBuf>,
    },
    /// Configure language, models and persona on an already running service.
    Configure {
        /// Read a setup document from standard input instead of showing prompts.
        #[arg(long)]
        from_stdin: bool,
    },
    /// Read deployment settings or validate them without starting the service.
    Config {
        #[command(subcommand)]
        action: ConfigAction,
    },
    /// Inspect this deployment. Human-readable in a terminal; JSON when piped.
    Status {
        /// Include technical diagnostics and history; always print readable text.
        #[arg(long, conflicts_with = "json")]
        details: bool,
    },
    /// Read the latest service log lines without starting a service.
    Logs {
        #[arg(long, default_value_t = 40, value_parser = clap::value_parser!(u16).range(1..=200))]
        lines: u16,
        #[arg(long, value_enum, default_value = "service")]
        source: crate::operator_logs::Source,
        /// Keep displaying new lines until Ctrl+C; never starts a service.
        #[arg(long)]
        follow: bool,
    },
    /// Generate a single-use pairing code valid for 30 minutes.
    Pair,
    /// Guide a desktop connection, including HTTPS checks for another device.
    Connect,
    /// List plugin connections and their IDs for collector enrollment.
    CollectorConnections {
        #[arg(long)]
        plugin_id: String,
    },
    /// Return source collection to the center after revoking its collector.
    ReleaseCollector {
        #[arg(long)]
        connection_id: String,
        #[arg(long)]
        source_type: String,
    },
    /// Issue a scoped source collector grant; does not grant center management access.
    PairCollector {
        #[arg(long)]
        connection_id: String,
        #[arg(long)]
        source_type: String,
    },
    /// Run a device source without starting a center. Use `collect --help` for commands.
    #[command(disable_help_flag = true)]
    Collect {
        #[arg(trailing_var_arg = true, allow_hyphen_values = true)]
        args: Vec<String>,
    },
    /// List paired devices.
    Clients,
    /// Revoke a paired device.
    Revoke {
        #[arg(long)]
        client_id: String,
    },
    /// Install and start the current user's macOS login service.
    Install,
    /// Start the installed macOS login service.
    Start,
    /// Stop the installed macOS login service.
    Stop,
    /// Restart the installed macOS login service.
    Restart,
    /// Remove the macOS login service, preserving all data.
    Uninstall,
}

#[derive(Subcommand)]
pub enum ConfigAction {
    Show,
    Validate,
    /// Change run mode or port, and inspect deployment folders.
    Edit,
    /// Read-only current-deployment checks and upgrade instructions.
    UpgradeCheck,
}

fn version() -> &'static str {
    static VERSION: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    VERSION.get_or_init(|| {
        format!(
            "{} (protocol {})",
            env!("CARGO_PKG_VERSION"),
            magi_service_contract::SERVER_PROTOCOL_VERSION
        )
    })
}

pub fn home_path(relative: &str) -> Result<PathBuf, String> {
    std::env::var_os("HOME")
        .or_else(|| std::env::var_os("USERPROFILE"))
        .map(|home| PathBuf::from(home).join(relative))
        .ok_or("User home is unavailable".into())
}

pub fn load_config(path: &Path) -> Result<ServerConfig, String> {
    if !path.try_exists().map_err(|e| e.to_string())? {
        return Err(format!(
            "No deployment configuration exists at {}.{}",
            path.display(),
            next_step(path, "open guided setup (or use init for automation)", &[])
        ));
    }
    ServerConfig::load(path)
        .map_err(|error| format!("Cannot load deployment at {}: {error}", path.display()))
}

pub fn execute(
    cli: Cli,
    output: &mut Option<crate::managed_output::ManagedOutput>,
) -> Result<(), String> {
    #[cfg(unix)]
    if let Some(Command::WorkerGuardian { drain_secs }) = cli.command {
        return magi_platform::worker_guardian::run(drain_secs);
    }
    if let Some(Command::Demo { worker, script }) = cli.command {
        if cli.config.is_some() || cli.init.supplied() {
            return Err("Demo mode does not accept deployment settings".into());
        }
        return crate::run_demo(worker, script);
    }
    let format = cli.output.format();
    if cli.output.json
        && matches!(
            &cli.command,
            None | Some(
                Command::Connect
                    | Command::Configure { from_stdin: false }
                    | Command::Config {
                        action: ConfigAction::Edit
                    }
            )
        )
    {
        return Err("This command is interactive. Use an explicit command for JSON output; configure accepts --from-stdin.".into());
    }
    if cli.output.json && matches!(&cli.command, Some(Command::Logs { follow: true, .. })) {
        return Err(
            "logs --follow streams log text. Omit --json, or omit --follow for a JSON snapshot."
                .into(),
        );
    }
    let path = match cli.config {
        Some(path) => path,
        None => home_path(".config/magi-server/server.json")?,
    };
    if !path.is_absolute() {
        return Err("Server configuration path must be absolute".into());
    }
    if cli.command.is_some()
        && !matches!(cli.command, Some(Command::Init | Command::Collect { .. }))
        && cli.init.supplied()
    {
        return Err(
            "Deployment initialization options only apply to init or first-run setup".into(),
        );
    }
    match cli.command {
        None => crate::console::launch(&path, cli.init),
        Some(Command::Init) => {
            if path.try_exists().map_err(|e| e.to_string())? {
                return Err(format!("Deployment already exists at {}. Run magi-server with the same --config path to manage it, or configure to edit its running Magi settings.", path.display()));
            }
            let data = match &cli.init.data_dir {
                Some(data) => data.clone(),
                None => home_path(".magi-center")?,
            };
            let config = create_config(&path, &cli.init, data, cli.init.port.unwrap_or(19080))?;
            format.print(&serde_json::json!({"command":"init", "config_path":path, "data_dir":config.data_dir, "started":false}), || Ok(command_output::initialized(&path, &config)))
        }
        Some(Command::Run {
            bootstrap_stdin,
            shutdown_on_stdin_close,
            log_file,
        }) => crate::run(
            path,
            bootstrap_stdin,
            shutdown_on_stdin_close,
            log_file,
            format,
            output,
        ),
        Some(Command::Collect { args }) => run_collector(&cli.init, cli.output, args),
        Some(Command::CollectorConnections { plugin_id }) => {
            if !magi_gateway_key(&plugin_id) {
                return Err("Invalid plugin identity".into());
            }
            let config = load_config(&path)?;
            crate::deployment_status::require_management(&config, &path, true)?;
            let api = crate::console_api::Api::connect(&config)?;
            let value = api.call("GET", &format!("/plugins/{plugin_id}/connections"), None)?;
            format.print(&value, || command_output::connections(&plugin_id, &value))
        }
        Some(Command::ReleaseCollector {
            connection_id,
            source_type,
        }) => {
            if !magi_gateway_key(&connection_id) {
                return Err("Invalid connection identity".into());
            }
            let config = load_config(&path)?;
            crate::deployment_status::require_management(&config, &path, true)?;
            let api = crate::console_api::Api::connect(&config)?;
            let value = api.call(
                "POST",
                &format!("/delivery/collector/{connection_id}/release"),
                Some(&serde_json::json!({"source_type":source_type})),
            )?;
            if value.get("ok").and_then(serde_json::Value::as_bool) != Some(true) {
                return Err("The service did not confirm the collector release".into());
            }
            format.print(&value, || {
                Ok(format!(
                    "{}\nConnection: {connection_id}\nSource: {source_type}",
                    Tone::Success.line("Source collection returned to this Magi server.")
                ))
            })
        }
        Some(Command::PairCollector {
            connection_id,
            source_type,
        }) => {
            let config = load_config(&path)?;
            crate::deployment_status::require_management(&config, &path, true)?;
            let api = crate::console_api::Api::connect(&config)?;
            let value = api.call(
                "POST",
                "/server/collector-grants",
                Some(&serde_json::json!({"connection_id":connection_id,"source_type":source_type})),
            )?;
            format.print(&value, || {
                command_output::pairing(&value, Some((&connection_id, &source_type)))
            })
        }
        Some(Command::Configure { from_stdin }) => {
            crate::console::configure(&path, from_stdin, format)
        }
        Some(Command::Connect) => {
            crate::console::terminal()?;
            let config = load_config(&path)?;
            crate::deployment_status::require_management(&config, &path, false)?;
            let api = crate::console_api::Api::connect(&config)?;
            crate::console_connection::guide(&config, &api.base_url)
        }
        Some(Command::Status { details }) => {
            let status = crate::deployment_status::inspect_path(&path)?;
            if format == Format::Json && !details {
                print_json(&serde_json::to_value(status).map_err(|e| e.to_string())?)
            } else {
                let setup = crate::status_output::inspect_setup(&status);
                println!("{}", crate::status_output::render(&status, &setup, details));
                Ok(())
            }
        }
        Some(Command::Logs {
            lines,
            source,
            follow,
        }) => crate::operator_logs::run(
            &load_config(&path)?,
            source,
            usize::from(lines),
            follow,
            cli.output.json,
        ),
        Some(Command::Config { action }) => {
            let config = load_config(&path)?;
            match action {
                ConfigAction::Show => {
                    format.print(&config, || command_output::configuration(&path, &config))
                }
                ConfigAction::Validate => {
                    validate_worker(&config)?;
                    format.print(&serde_json::json!({"valid":true, "config_path":path, "runtime_files_present":true}), || Ok(format!("{}\nConfig: {}\nRuntime files are present. This does not check service or model readiness.{}", Tone::Success.line("Deployment configuration is valid."), path.display(), next_step(&path, "check service state", &["status"]))))
                }
                ConfigAction::Edit => {
                    crate::console::terminal()?;
                    let mut foreground = None;
                    crate::console_deployment::menu(&path, &mut foreground)?;
                    if let Some(child) = foreground {
                        println!("Running in foreground. Press Ctrl+C to stop this service.");
                        child.wait()?;
                    }
                    Ok(())
                }
                ConfigAction::UpgradeCheck => {
                    let check = crate::console_deployment::upgrade_check(&path)?;
                    format.print(
                        &serde_json::json!({"config_path":path, "read_only":true, "report":check}),
                        || Ok(format!("{}\n{check}", Tone::Info.line("Upgrade checklist"))),
                    )
                }
            }
        }
        Some(command) => {
            use crate::console_api::Request;
            let request = match &command {
                Command::Pair => Request::Pair,
                Command::Clients => Request::Clients,
                Command::Revoke { client_id } => Request::Revoke {
                    client_id: client_id.clone(),
                },
                Command::Install
                | Command::Start
                | Command::Stop
                | Command::Restart
                | Command::Uninstall => {
                    let action = match command {
                        Command::Install => "install",
                        Command::Start => "start",
                        Command::Stop => "stop",
                        Command::Restart => "restart",
                        _ => "uninstall",
                    };
                    let value = crate::service_install::execute_cli(action, &path, format)?;
                    return format.print(&value, || command_output::lifecycle(&path, &value));
                }
                _ => unreachable!(),
            };
            let config = load_config(&path)?;
            crate::deployment_status::require_management(&config, &path, false)?;
            let value = crate::console_api::management(&config, request)?;
            match command {
                Command::Pair => format.print(&value, || {
                    let mut text = command_output::pairing(&value, None)?;
                    text.push_str(&next_step(&path, "show this service's address", &["status"]));
                    Ok(text)
                }),
                Command::Clients => format.print(&value, || command_output::clients(&path, &value)),
                Command::Revoke { client_id } => format.print(&serde_json::json!({"revoked":true, "client_id":client_id}), || Ok(format!("{}\nDevice ID: {client_id}\nThe device must pair again to regain access.{}", Tone::Success.line("Device access revoked."), next_step(&path, "review paired devices", &["clients"])))),
                _ => unreachable!(),
            }
        }
    }
}

pub fn print_json(value: &serde_json::Value) -> Result<(), String> {
    println!(
        "{}",
        serde_json::to_string_pretty(value).map_err(|e| e.to_string())?
    );
    Ok(())
}

pub fn validate_worker(config: &ServerConfig) -> Result<(), String> {
    config.validate()?;
    for path in [&config.worker.executable, &config.worker.plugin_python] {
        if !path.is_file() {
            return Err(format!("Runtime executable is missing: {}", path.display()));
        }
    }
    Ok(())
}

pub fn create_config(
    path: &Path,
    options: &InitOptions,
    data: PathBuf,
    port: u16,
) -> Result<ServerConfig, String> {
    let mut config = if let Some(project) = &options.development_root {
        ServerConfig::for_development(project, data)
    } else {
        let bundle = options.bundle_root.clone().unwrap_or(
            std::env::current_exe()
                .map_err(|e| e.to_string())?
                .parent()
                .ok_or("Service bundle directory is unavailable")?
                .to_owned(),
        );
        ServerConfig::for_bundle(&bundle, data)
    };
    config.port = port;
    validate_worker(&config)
        .map_err(|error| format!("{error}. Use --development-root for a source checkout."))?;
    create_private_file(
        path,
        &serde_json::to_vec_pretty(&config).map_err(|e| e.to_string())?,
    )?;
    Ok(config)
}

pub fn create_private_file(path: &Path, bytes: &[u8]) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600).custom_flags(libc::O_NOFOLLOW);
    }
    let mut file = options
        .open(path)
        .map_err(|e| format!("Cannot create {}: {e}", path.display()))?;
    file.write_all(bytes)
        .and_then(|_| file.sync_all())
        .map_err(|e| e.to_string())
}

pub fn replace_private_file(path: &Path, bytes: &[u8]) -> Result<(), String> {
    match std::fs::symlink_metadata(path) {
        Ok(metadata) => {
            if !metadata.is_file() {
                return Err("Configuration must be a regular file, not a link".into());
            }
            #[cfg(unix)]
            {
                use std::os::unix::fs::MetadataExt;
                if metadata.nlink() != 1 || metadata.uid() != unsafe { libc::geteuid() } {
                    return Err(
                        "Configuration must be owned exclusively by the current account".into(),
                    );
                }
            }
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
        Err(error) => return Err(error.to_string()),
    }
    let temporary = path.with_extension(format!("{}.tmp", uuid::Uuid::new_v4().simple()));
    let result = create_private_file(&temporary, bytes)
        .and_then(|_| std::fs::rename(&temporary, path).map_err(|e| e.to_string()));
    if result.is_err() {
        let _ = std::fs::remove_file(&temporary);
    }
    result
}

fn run_collector(options: &InitOptions, output: Options, args: Vec<String>) -> Result<(), String> {
    let data = options
        .data_dir
        .clone()
        .unwrap_or(home_path(".magi-collector")?);
    let config = if let Some(project) = &options.development_root {
        ServerConfig::for_development(project, data)
    } else {
        let bundle = options.bundle_root.clone().unwrap_or(
            std::env::current_exe()
                .map_err(|e| e.to_string())?
                .parent()
                .ok_or("Bundle directory is unavailable")?
                .to_owned(),
        );
        ServerConfig::for_bundle(&bundle, data)
    };
    validate_worker(&config)?;
    // The collector runs in Python, so pass the Rust entry point before exec.
    let launcher = match std::env::var_os("MAGI_CLI_LAUNCHER") {
        Some(launcher) => launcher,
        None => std::env::current_exe()
            .map_err(|e| e.to_string())?
            .into_os_string(),
    };
    let mut command = std::process::Command::new(&config.worker.executable);
    command.args(&config.worker.args).arg("--collector");
    if output.json {
        command.arg("--json");
    }
    if output.text {
        command.arg("--text");
    }
    command
        .args(args)
        .env("MAGI_CLI_LAUNCHER", launcher)
        .env("MAGI_HOME", &config.data_dir)
        .env("MAGI_PLUGIN_PYTHON", &config.worker.plugin_python)
        .env_remove("MAGI_IPC_AUTH_TOKEN")
        .env_remove("MAGI_IPC_SOCKET")
        .env_remove("MAGI_SERVER_PARENT_PID")
        .env_remove("MAGI_DATA_EPOCH")
        .env_remove("MAGI_BACKEND_LOG_FILE");
    if let Some(cwd) = &config.worker.working_directory {
        command.current_dir(cwd);
    }
    if config.worker.python_path.is_empty() {
        command.env_remove("PYTHONPATH");
    } else {
        command.env(
            "PYTHONPATH",
            std::env::join_paths(&config.worker.python_path).map_err(|e| e.to_string())?,
        );
    }
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        Err(format!("Collector could not start: {}", command.exec()))
    }
    #[cfg(not(unix))]
    {
        let status = command.status().map_err(|e| e.to_string())?;
        if status.success() {
            Ok(())
        } else {
            Err("Collector exited with an error".into())
        }
    }
}

fn magi_gateway_key(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 128
        && value
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"-_.".contains(&c))
}
