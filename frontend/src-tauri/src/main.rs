// Jiraiya desktop shell.
//
// The window hosts the React interface. Story logic lives in a Python backend that this shell
// starts on launch and stops on exit. The backend binds 127.0.0.1 on a free port, prints
// "JIRAIYA_READY <port> <token>" once, and accepts only requests carrying that one-time token.
// Closing its stdin tells it to shut down (it then frees local model memory if asked to).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager, RunEvent, State};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[derive(Clone, serde::Serialize)]
struct BackendInfo {
    port: u16,
    token: String,
}

#[derive(Default)]
struct Backend {
    child: Mutex<Option<Child>>,
    info: Mutex<Option<BackendInfo>>,
    error: Mutex<Option<String>>,
}

/// Packaged app: the backend executable sits next to Jiraiya.exe.
/// Development: run the Python package from the repository's backend folder.
fn backend_command() -> Option<Command> {
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?;
    for name in ["jiraiya-backend.exe", "jiraiya-backend"] {
        let candidate = dir.join(name);
        if candidate.is_file() {
            return Some(Command::new(candidate));
        }
    }
    let repo_backend: Option<PathBuf> = exe
        .ancestors()
        .map(|a| a.join("backend"))
        .find(|b| b.join("jiraiya_backend").is_dir());
    repo_backend.map(|backend| {
        let mut cmd = Command::new("python");
        cmd.args(["-m", "jiraiya_backend"]).current_dir(backend);
        cmd
    })
}

fn start_backend(app: &AppHandle) {
    let state: State<Backend> = app.state();
    let Some(mut cmd) = backend_command() else {
        *state.error.lock().unwrap() = Some("The Jiraiya backend was not found next to the app.".into());
        return;
    };
    cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
    #[cfg(windows)]
    cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    match cmd.spawn() {
        Ok(mut child) => {
            let stdout = child.stdout.take();
            *state.child.lock().unwrap() = Some(child);
            let handle = app.clone();
            std::thread::spawn(move || {
                let Some(stdout) = stdout else { return };
                for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                    if let Some(rest) = line.strip_prefix("JIRAIYA_READY ") {
                        let mut parts = rest.split_whitespace();
                        if let (Some(port), Some(token)) = (parts.next(), parts.next()) {
                            if let Ok(port) = port.parse::<u16>() {
                                let st: State<Backend> = handle.state();
                                *st.info.lock().unwrap() = Some(BackendInfo { port, token: token.to_string() });
                            }
                        }
                    }
                    // Keep draining stdout so the backend never blocks on a full pipe.
                }
                let st: State<Backend> = handle.state();
                if st.info.lock().unwrap().is_none() {
                    *st.error.lock().unwrap() = Some("The Jiraiya backend stopped during start-up.".into());
                }
            });
        }
        Err(_) => {
            *state.error.lock().unwrap() =
                Some("Could not start the Jiraiya backend (is Python installed for development runs?).".into());
        }
    }
}

fn stop_backend(app: &AppHandle) {
    let state: State<Backend> = app.state();
    let child = state.child.lock().unwrap().take();
    if let Some(mut child) = child {
        drop(child.stdin.take()); // EOF = orderly shutdown request
        let deadline = Instant::now() + Duration::from_secs(4);
        while Instant::now() < deadline {
            if let Ok(Some(_)) = child.try_wait() {
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        let _ = child.kill();
        let _ = child.wait();
    }
}

#[tauri::command]
fn backend_info(state: State<Backend>) -> Result<Option<BackendInfo>, String> {
    if let Some(err) = state.error.lock().unwrap().clone() {
        return Err(err);
    }
    Ok(state.info.lock().unwrap().clone())
}

fn main() {
    let app = tauri::Builder::default()
        // One window at a time: two windows on the same story could overwrite each other's draft.
        // A second launch just brings the existing window to the front.
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.unminimize();
                let _ = w.show();
                let _ = w.set_focus();
            }
        }))
        .manage(Backend::default())
        .invoke_handler(tauri::generate_handler![backend_info])
        .setup(|app| {
            start_backend(app.handle());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("failed to build the Jiraiya window");
    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            stop_backend(handle);
        }
    });
}
