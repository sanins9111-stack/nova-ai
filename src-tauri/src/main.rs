#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::Serialize;
use std::{
    io::{Read, Write},
    net::{TcpListener, TcpStream, SocketAddr},
    path::{Path, PathBuf},
    sync::Mutex,
    thread,
    time::Duration,
};
use tauri::{Manager, RunEvent, State};
use tauri_plugin_shell::{
    process::{CommandChild, CommandEvent},
    ShellExt,
};

#[derive(Serialize, Clone)]
#[serde(rename_all = "camelCase")]
struct BackendConfig {
    base_url: String,
    token: String,
}

struct BackendState {
    config: BackendConfig,
    port: u16,
    child: Mutex<Option<CommandChild>>,
}

#[tauri::command]
fn get_backend_config(state: State<'_, BackendState>) -> BackendConfig {
    state.config.clone()
}

fn wait_until_backend_is_ready(port: u16, token: &str, log_path: &Path) -> Result<(), String> {
    let address = SocketAddr::from(([127, 0, 0, 1], port));
    // Match the installer smoke test and allow time for one-file extraction on
    // slower Windows machines or first launches with real-time virus scanning.
    for _ in 0..240 {
        if let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_millis(300)) {
            let _ = stream.set_read_timeout(Some(Duration::from_secs(1)));
            let request = format!(
                "GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nConnection: close\r\n\r\n"
            );
            if stream.write_all(request.as_bytes()).is_ok() {
                let mut response = [0_u8; 512];
                if let Ok(count) = stream.read(&mut response) {
                    let head = String::from_utf8_lossy(&response[..count]);
                    if head.starts_with("HTTP/1.1 200") || head.starts_with("HTTP/1.0 200") {
                        return Ok(());
                    }
                }
            }
        }
        thread::sleep(Duration::from_millis(250));
    }
    Err(format!(
        "NOVA's local backend did not become ready in 60 seconds. Backend log: {}",
        log_path.display()
    ))
}

fn request_backend_shutdown(port: u16, token: &str) {
    let address = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_secs(1)) else {
        return;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(8)));
    let request = format!(
        "POST /api/shutdown HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    );
    if stream.write_all(request.as_bytes()).is_ok() {
        let mut response = [0_u8; 128];
        if let Ok(count) = stream.read(&mut response) {
            let head = String::from_utf8_lossy(&response[..count]);
            if !head.starts_with("HTTP/1.1 200") && !head.starts_with("HTTP/1.0 200") {
                eprintln!("[NOVA backend] Orderly shutdown request returned an unexpected response.");
            }
        }
    }
}

fn start_backend<R: tauri::Runtime>(app: &tauri::AppHandle<R>) -> Result<BackendState, Box<dyn std::error::Error>> {
    // Bind port 0 so Windows chooses an available ephemeral loopback port.
    let listener = TcpListener::bind("127.0.0.1:0")?;
    let port = listener.local_addr()?.port();
    drop(listener);

    let token = uuid::Uuid::new_v4().simple().to_string();
    let data_dir: PathBuf = app.path().app_local_data_dir()?;
    std::fs::create_dir_all(&data_dir)?;

    let port_arg = port.to_string();
    let command = app
        .shell()
        .sidecar("nova-backend")?
        .args(["--host", "127.0.0.1", "--port", port_arg.as_str()])
        .env("NOVA_DATA_DIR", data_dir.as_os_str())
        .env("NOVA_API_TOKEN", token.as_str())
        .env("PYTHONUTF8", "1")
        .set_process_group(true);

    let (mut events, child) = command.spawn()?;

    // Consume process output so the child's pipes cannot fill and block the backend.
    tauri::async_runtime::spawn(async move {
        while let Some(event) = events.recv().await {
            match event {
                CommandEvent::Stderr(line) => {
                    eprintln!("[NOVA backend] {}", String::from_utf8_lossy(&line));
                }
                CommandEvent::Stdout(line) => {
                    println!("[NOVA backend] {}", String::from_utf8_lossy(&line));
                }
                CommandEvent::Error(error) => {
                    eprintln!("[NOVA backend process error] {error}");
                }
                CommandEvent::Terminated(payload) => {
                    eprintln!("[NOVA backend exited] code={:?} signal={:?}", payload.code, payload.signal);
                }
                _ => {}
            }
        }
    });

    if let Err(error) = wait_until_backend_is_ready(port, &token, &data_dir.join("logs").join("nova.log")) {
        let _ = child.kill();
        return Err(error.into());
    }

    Ok(BackendState {
        config: BackendConfig {
            base_url: format!("http://127.0.0.1:{port}"),
            token,
        },
        port,
        child: Mutex::new(Some(child)),
    })
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let state = start_backend(&app.handle())?;
            app.manage(state);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![get_backend_config])
        .build(tauri::generate_context!())
        .expect("error while building NOVA desktop application");

    // Tauri 2 exposes the global event-loop callback on App::run, not Builder.
    // Keep shutdown ordered: ask Python to cancel requests/unload Ollama, then
    // terminate the sidecar process as a final safeguard.
    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            if let Some(state) = app_handle.try_state::<BackendState>() {
                request_backend_shutdown(state.port, &state.config.token);
                if let Ok(mut child) = state.child.lock() {
                    if let Some(process) = child.take() {
                        let _ = process.kill();
                    }
                }
            }
        }
    });
}
