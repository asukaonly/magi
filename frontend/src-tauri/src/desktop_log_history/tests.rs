use super::{DesktopLogRuntime, DesktopLogWriter, SynchronizedLogger, DESKTOP_LOG_FILE_NAME};
use log::{Level, LevelFilter, Log, Metadata, Record};
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::sync::{mpsc, Arc, Barrier, Mutex};
use std::thread;
use std::time::Duration;

fn test_root(name: &str) -> PathBuf {
    std::env::temp_dir().join(format!(
        "magi-desktop-log-{name}-{}-{:?}",
        std::process::id(),
        thread::current().id()
    ))
}

fn build_runtime(root: &PathBuf, max_size: u64) -> (DesktopLogRuntime, impl Log) {
    let log_dir = root.join("logs");
    let (runtime, logger, _) =
        DesktopLogRuntime::build(log_dir, max_size, LevelFilter::Trace).unwrap();
    (runtime, logger)
}

fn write_log(logger: &impl Log, message: &str) {
    logger.log(
        &Record::builder()
            .level(Level::Info)
            .target("desktop-test")
            .args(format_args!("{message}"))
            .build(),
    );
    logger.flush();
}

#[test]
fn clears_desktop_logs_without_touching_backend_logs() {
    let root = test_root("clear");
    let _ = fs::remove_dir_all(&root);
    let (runtime, logger) = build_runtime(&root, 1024);
    let log_dir = root.join("logs");
    write_log(&logger, "old desktop content");
    fs::write(log_dir.join("desktop_2026-07-31.log"), "old archive").unwrap();
    fs::write(
        log_dir.join("desktop_2026-07-31.log.bak"),
        "old collision archive",
    )
    .unwrap();
    fs::write(log_dir.join("backend.log"), "old sidecar output").unwrap();

    let result = runtime.clear();

    assert_eq!(result.failed_entries, 0);
    assert_eq!(result.cleared_entries, 3);
    assert_eq!(
        fs::read_to_string(log_dir.join(DESKTOP_LOG_FILE_NAME)).unwrap(),
        ""
    );
    assert_eq!(
        fs::read_to_string(log_dir.join("desktop_2026-07-31.log")).unwrap(),
        ""
    );
    assert_eq!(
        fs::read_to_string(log_dir.join("desktop_2026-07-31.log.bak")).unwrap(),
        ""
    );
    assert_eq!(
        fs::read_to_string(log_dir.join("backend.log")).unwrap(),
        "old sidecar output"
    );

    write_log(&logger, "fresh desktop content");
    let refreshed = fs::read_to_string(log_dir.join(DESKTOP_LOG_FILE_NAME)).unwrap();
    assert!(refreshed.contains("fresh desktop content"));
    assert!(!refreshed.contains("old desktop content"));

    let _ = fs::remove_dir_all(&root);
}

#[test]
fn clearing_resets_rotation_size_state() {
    let root = test_root("rotation");
    let _ = fs::remove_dir_all(&root);
    let (runtime, logger) = build_runtime(&root, 600);
    let active = root.join("logs").join(DESKTOP_LOG_FILE_NAME);
    write_log(&logger, &"old".repeat(100));

    assert_eq!(runtime.clear().failed_entries, 0);
    write_log(&logger, &"fresh".repeat(60));

    let text = fs::read_to_string(&active).unwrap();
    assert!(text.contains("fresh"));
    assert!(!text.contains("oldold"));
    let _ = fs::remove_dir_all(&root);
}

#[cfg(unix)]
#[test]
fn rejects_legacy_hard_links_without_touching_the_outside_file() {
    let root = test_root("hard-link");
    let _ = fs::remove_dir_all(&root);
    let (runtime, _logger) = build_runtime(&root, 1024);
    let outside = root.join("outside.txt");
    fs::write(&outside, "must stay").unwrap();
    fs::hard_link(&outside, root.join("logs").join("desktop_old.log")).unwrap();

    let result = runtime.clear();

    assert_eq!(result.failed_entries, 1);
    assert_eq!(fs::read_to_string(&outside).unwrap(), "must stay");
    let _ = fs::remove_dir_all(&root);
}

#[cfg(unix)]
#[test]
fn refuses_to_truncate_an_active_log_with_an_outside_hard_link() {
    let root = test_root("active-hard-link");
    let _ = fs::remove_dir_all(&root);
    let (runtime, logger) = build_runtime(&root, 1024);
    let active = root.join("logs").join(DESKTOP_LOG_FILE_NAME);
    write_log(&logger, "old desktop content");
    let outside_link = root.join("outside-desktop.log");
    fs::hard_link(&active, &outside_link).unwrap();

    let result = runtime.clear();

    assert_eq!(result.failed_entries, 1);
    assert!(fs::read_to_string(&active)
        .unwrap()
        .contains("old desktop content"));
    assert!(fs::read_to_string(&outside_link)
        .unwrap()
        .contains("old desktop content"));
    let _ = fs::remove_dir_all(&root);
}

#[cfg(unix)]
#[test]
fn clears_the_owned_handle_but_rejects_a_replaced_log_directory() {
    let root = test_root("replaced-root");
    let _ = fs::remove_dir_all(&root);
    let (runtime, logger) = build_runtime(&root, 1024);
    let log_dir = root.join("logs");
    let moved_dir = root.join("logs-old");
    write_log(&logger, "old desktop content");
    fs::rename(&log_dir, &moved_dir).unwrap();
    fs::create_dir_all(&log_dir).unwrap();
    fs::write(log_dir.join(DESKTOP_LOG_FILE_NAME), "untrusted replacement").unwrap();

    let result = runtime.clear();

    assert!(result.failed_entries > 0);
    assert_eq!(
        fs::read_to_string(moved_dir.join(DESKTOP_LOG_FILE_NAME)).unwrap(),
        ""
    );
    assert_eq!(
        fs::read_to_string(log_dir.join(DESKTOP_LOG_FILE_NAME)).unwrap(),
        "untrusted replacement"
    );
    let _ = fs::remove_dir_all(&root);
}

#[cfg(unix)]
#[test]
fn refuses_a_symlinked_log_directory_at_startup() {
    use std::os::unix::fs::symlink;

    let root = test_root("root-symlink");
    let _ = fs::remove_dir_all(&root);
    let outside = root.join("outside");
    fs::create_dir_all(&outside).unwrap();
    symlink(&outside, root.join("logs")).unwrap();

    assert!(DesktopLogRuntime::build(root.join("logs"), 1024, LevelFilter::Info,).is_err());
    let _ = fs::remove_dir_all(&root);
}

#[cfg(unix)]
#[test]
fn protected_startup_rejects_unsafe_roots_before_opening_logs() {
    use std::os::unix::fs::{symlink, PermissionsExt};

    for unsafe_root in ["client", "logs"] {
        let root = test_root(&format!("protected-startup-{unsafe_root}"));
        let _ = fs::remove_dir_all(&root);
        let client_dir = root.join("client");
        let log_dir = root.join("logs");
        fs::create_dir_all(&client_dir).unwrap();
        fs::create_dir_all(&log_dir).unwrap();
        let external = root.join("external-secret");
        fs::write(&external, "outside").unwrap();
        fs::set_permissions(&external, fs::Permissions::from_mode(0o644)).unwrap();
        symlink(&external, root.join(unsafe_root).join("unsafe-entry")).unwrap();

        assert!(DesktopLogRuntime::build_protected(
            &client_dir,
            log_dir.clone(),
            1024,
            LevelFilter::Info,
        )
        .is_err());
        assert!(!log_dir.join(DESKTOP_LOG_FILE_NAME).exists());
        assert_eq!(fs::read_to_string(&external).unwrap(), "outside");
        assert_eq!(
            fs::metadata(&external).unwrap().permissions().mode() & 0o777,
            0o644
        );
        fs::remove_dir_all(&root).unwrap();
    }
}

#[cfg(unix)]
#[test]
fn protected_startup_secures_legacy_data_and_creates_private_log() {
    use std::os::unix::fs::PermissionsExt;

    let root = test_root("protected-startup-success");
    let _ = fs::remove_dir_all(&root);
    let client_dir = root.join("client");
    let log_dir = root.join("logs");
    for directory in [&client_dir, &log_dir] {
        fs::create_dir_all(directory).unwrap();
        fs::set_permissions(directory, fs::Permissions::from_mode(0o755)).unwrap();
        fs::write(directory.join("legacy.txt"), "private").unwrap();
        fs::set_permissions(
            directory.join("legacy.txt"),
            fs::Permissions::from_mode(0o644),
        )
        .unwrap();
    }
    let (runtime, logger, _) =
        DesktopLogRuntime::build_protected(&client_dir, log_dir.clone(), 1024, LevelFilter::Info)
            .unwrap();
    write_log(&logger, "started after protection");
    for directory in [&client_dir, &log_dir] {
        assert_eq!(
            fs::metadata(directory).unwrap().permissions().mode() & 0o777,
            0o700
        );
        assert_eq!(
            fs::metadata(directory.join("legacy.txt"))
                .unwrap()
                .permissions()
                .mode()
                & 0o777,
            0o600
        );
    }
    let log_file = log_dir.join(DESKTOP_LOG_FILE_NAME);
    assert_eq!(
        fs::metadata(&log_file).unwrap().permissions().mode() & 0o777,
        0o600
    );
    assert!(fs::read_to_string(log_file)
        .unwrap()
        .contains("started after protection"));
    drop(logger);
    drop(runtime);
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn concurrent_clear_operations_remain_serialized() {
    let root = test_root("concurrent-clear");
    let _ = fs::remove_dir_all(&root);
    let (runtime, logger) = build_runtime(&root, 1024);
    write_log(&logger, "old desktop content");
    let runtime = Arc::new(runtime);
    let start = Arc::new(Barrier::new(3));
    let mut joins = Vec::new();
    for _ in 0..2 {
        let runtime = Arc::clone(&runtime);
        let start = Arc::clone(&start);
        joins.push(thread::spawn(move || {
            start.wait();
            runtime.clear()
        }));
    }
    start.wait();

    for join in joins {
        assert_eq!(join.join().unwrap().failed_entries, 0);
    }
    write_log(&logger, "fresh desktop content");
    let text = fs::read_to_string(root.join("logs").join(DESKTOP_LOG_FILE_NAME)).unwrap();
    assert!(text.contains("fresh desktop content"));
    assert!(!text.contains("old desktop content"));
    let _ = fs::remove_dir_all(&root);
}

struct BlockingLogger {
    entered: mpsc::Sender<()>,
    release: Mutex<mpsc::Receiver<()>>,
    writer: Mutex<DesktopLogWriter>,
}

impl Log for BlockingLogger {
    fn enabled(&self, _metadata: &Metadata<'_>) -> bool {
        true
    }

    fn log(&self, record: &Record<'_>) {
        self.entered.send(()).unwrap();
        self.release.lock().unwrap().recv().unwrap();
        let mut writer = self.writer.lock().unwrap();
        write!(writer, "{}", record.args()).unwrap();
        writer.flush().unwrap();
    }

    fn flush(&self) {}
}

#[test]
fn clear_waits_for_an_in_flight_log_write_before_truncating() {
    let root = test_root("in-flight-write");
    let _ = fs::remove_dir_all(&root);
    let (runtime, _unused_logger) = build_runtime(&root, 1024);
    let (entered_tx, entered_rx) = mpsc::channel();
    let (release_tx, release_rx) = mpsc::channel();
    let logger = SynchronizedLogger {
        gate: Arc::clone(&runtime.gate),
        inner: Box::new(BlockingLogger {
            entered: entered_tx,
            release: Mutex::new(release_rx),
            writer: Mutex::new(DesktopLogWriter {
                active: Arc::clone(&runtime.active),
                buffer: Vec::new(),
            }),
        }),
    };
    let log_thread = thread::spawn(move || write_log(&logger, "old queued content"));
    entered_rx.recv().unwrap();

    let runtime = Arc::new(runtime);
    let (cleared_tx, cleared_rx) = mpsc::channel();
    let clear_runtime = Arc::clone(&runtime);
    let clear_thread = thread::spawn(move || {
        let result = clear_runtime.clear();
        cleared_tx.send(result).unwrap();
    });
    assert!(cleared_rx.recv_timeout(Duration::from_millis(50)).is_err());

    release_tx.send(()).unwrap();
    log_thread.join().unwrap();
    let result = cleared_rx.recv_timeout(Duration::from_secs(2)).unwrap();
    clear_thread.join().unwrap();

    assert_eq!(result.failed_entries, 0);
    assert_eq!(
        fs::read_to_string(root.join("logs").join(DESKTOP_LOG_FILE_NAME)).unwrap(),
        ""
    );
    let _ = fs::remove_dir_all(&root);
}
