//! Kai desktop shell (Tauri 2): starts the Python server + worker, opens the UI in a native window,
//! tray icon with toasts, close-to-tray, single instance, graceful shutdown.
//! The page talks to the local server over HTTP only (no Tauri IPC is exposed to it).

mod api;
mod events;
mod supervisor;

use api::Api;
use serde_json::json;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;
use supervisor::{ensure_ollama, kill_stale_servers, Launch, Supervisor};
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder, WindowEvent};
use tokio::sync::Mutex;

const PORT: u16 = 8787;
const OLLAMA: &str = "http://localhost:11434";

struct AppState {
    api: Api,
    sup: Arc<Mutex<Supervisor>>,
    mute_item: MenuItem<tauri::Wry>,
}

fn new_token() -> String {
    format!("{}{}", uuid::Uuid::new_v4().simple(), uuid::Uuid::new_v4().simple())
}

/// Where the Python server lives: bundled next to the app (installed) or the repo's venv (development).
fn resolve_launch(app: &AppHandle, token: &str) -> Launch {
    let resource = app.path().resource_dir().ok();
    let bundled = resource.as_ref().map(|r| r.join("server").join("kai-server.exe")).filter(|p| p.exists());
    let repo = PathBuf::from(env!("CARGO_MANIFEST_DIR")).parent().and_then(Path::parent).map(Path::to_path_buf).unwrap_or_default();
    let app_exe = std::env::current_exe().map(|p| p.display().to_string()).unwrap_or_default();
    let dev_python = repo.join(".venv").join("Scripts").join("python.exe");
    let (exe, prefix, default_home, cwd) = if dev_python.exists() {
        (dev_python, vec!["-m".to_string(), "kai".to_string()], repo.clone(), Some(repo.clone()))
    } else if let Some(exe) = bundled {
        (exe.clone(), vec![], app.path().app_data_dir().unwrap_or_else(|_| repo.clone()), exe.parent().map(Path::to_path_buf))
    } else {
        (repo.join(".venv").join("Scripts").join("python.exe"), vec!["-m".to_string(), "kai".to_string()], repo.clone(), Some(repo.clone()))
    };
    let home = std::env::var("KAI_HOME")
        .or_else(|_| std::env::var("KAI_HOME"))
        .map(PathBuf::from)
        .unwrap_or(default_home);
    let mut env = vec![
        ("KAI_HOME".to_string(), home.display().to_string()),
        ("KAI_HOME".to_string(), home.display().to_string()),
        ("KAI_TOKEN".to_string(), token.to_string()),
        ("KAI_TOKEN".to_string(), token.to_string()),
        ("KAI_APP_EXE".to_string(), app_exe.clone()),
        ("KAI_APP_EXE".to_string(), app_exe), // Settings > "Start with Windows" registers this executable
        ("PYTHONUTF8".to_string(), "1".to_string()),
    ];
    if let Ok(v) = std::env::var("PATH") {
        env.push(("PATH".to_string(), v));
    }
    // Source checkout: runtime state lives in the hidden `.kai/` folder (see kai/paths.py state_dir); a relocated app keeps it flat.
    let state = if home == repo { home.join(".kai") } else { home.clone() };
    Launch { exe, prefix, env, cwd, log_dir: state.join("data").join("logs"), port: PORT }
}

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

fn create_window(app: &AppHandle, api: &Api, visible: bool) {
    let url = format!("{}/app/?token={}", api.base, api.token);
    log::info!("create_window: starting with url={}, visible={}", url, visible);
    match url.parse() {
        Ok(u) => {
            let built = WebviewWindowBuilder::new(app, "main", WebviewUrl::External(u))
                .title("Kai")
                .inner_size(1240.0, 820.0)
                .min_inner_size(760.0, 520.0)
                .visible(visible)
                .build();
            match built {
                Ok(w) => {
                    log::info!("create_window: window built successfully");
                    if visible {
                        let _ = w.show();
                        let _ = w.unminimize();
                        let _ = w.set_focus();
                        log::info!("create_window: window shown, unminimized, and focused");
                    }
                }
                Err(e) => log::error!("create_window: could not create window: {e}"),
            }
        }
        Err(e) => log::error!("bad url: {e}"),
    }
}


fn build_tray(app: &AppHandle) -> tauri::Result<MenuItem<tauri::Wry>> {
    let open = MenuItem::with_id(app, "open", "Open Kai", true, None::<&str>)?;
    let brief = MenuItem::with_id(app, "brief", "Refresh brief now", true, None::<&str>)?;
    let mute = MenuItem::with_id(app, "mute", "Mute notifications", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
    let sep = PredefinedMenuItem::separator(app)?;
    let menu = Menu::with_items(app, &[&open, &brief, &mute, &sep, &quit])?;
    TrayIconBuilder::with_id("main")
        .icon(app.default_window_icon().expect("app icon").clone())
        .tooltip("Kai")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| {
            let app = app.clone();
            match event.id.as_ref() {
                "open" => show_main(&app),
                "brief" => {
                    show_main(&app);
                    tauri::async_runtime::spawn(async move {
                        let api = app.state::<AppState>().api.clone();
                        if let Err(e) = api.post("/api/jobs/morning_brief/run", json!({})).await {
                            log::warn!("brief trigger failed: {e}");
                        }
                    });
                }
                "mute" => {
                    tauri::async_runtime::spawn(async move {
                        let st = app.state::<AppState>();
                        let now = st.api.muted().await;
                        match st.api.put("/api/notify/mute", json!({ "value": !now })).await {
                            Ok(v) => {
                                let muted = v["muted"].as_bool().unwrap_or(!now);
                                let _ = st.mute_item.set_text(if muted { "Unmute notifications" } else { "Mute notifications" });
                            }
                            Err(e) => log::warn!("mute toggle failed: {e}"),
                        }
                    });
                }
                "quit" => {
                    tauri::async_runtime::spawn(async move { quit_app(&app).await });
                }
                _ => {}
            }
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event {
                show_main(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(mute)
}

async fn quit_app(app: &AppHandle) {
    let sup = app.state::<AppState>().sup.clone();
    let _ = tokio::time::timeout(Duration::from_secs(25), async { sup.lock().await.stop_all().await }).await;
    app.exit(0);
}

async fn boot(app: AppHandle, minimized: bool) {
    let st = app.state::<AppState>();
    let (api, sup) = (st.api.clone(), st.sup.clone());
    log::info!("boot: ensuring ollama...");
    ensure_ollama(OLLAMA).await;
    let _ = tokio::task::spawn_blocking(kill_stale_servers).await; // leftovers of an earlier run would hold the port with another token
    log::info!("boot: starting processes...");
    sup.lock().await.start_all();
    // supervision loop
    {
        let sup = sup.clone();
        tauri::async_runtime::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_secs(2)).await;
                sup.lock().await.check().await;
            }
        });
    }
    log::info!("boot: checking server health on {}...", api.base);
    let mut ready = false;
    for i in 0..90 {
        if api.healthy().await {
            log::info!("boot: server is healthy (attempt {})", i + 1);
            ready = true;
            break;
        }
        tokio::time::sleep(Duration::from_secs(1)).await;
    }
    if !ready {
        log::error!("server did not become healthy in 90 s");
    }
    log::info!("boot: calling create_window (minimized={})...", minimized);
    create_window(&app, &api, !minimized);
    log::info!("boot: spawning events listener");
    tauri::async_runtime::spawn(events::run(app.clone(), api));
}


#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let minimized = std::env::args().any(|a| a == "--minimized");
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_log::Builder::new().level(log::LevelFilter::Info).build())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main(app))) // a second launch just shows the window
        .setup(move |app| {
            let handle = app.handle().clone();
            let token = std::env::var("KAI_TOKEN")
                .or_else(|_| std::env::var("KAI_TOKEN"))
                .unwrap_or_else(|_| new_token());
            let api = Api::new(PORT, &token);
            let launch = resolve_launch(&handle, &token);
            let mute_item = build_tray(&handle)?;
            let sup = Arc::new(Mutex::new(Supervisor::new(launch, api.clone())));
            app.manage(AppState { api, sup, mute_item });
            let h = handle.clone();
            tauri::async_runtime::spawn(async move { boot(h, minimized).await });
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == "main" {
                    api.prevent_close(); // close-to-tray: Quit is in the tray menu
                    let _ = window.hide();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building Kai");

    app.run(|handle, event| {
        if let RunEvent::ExitRequested { code, api, .. } = &event {
            // Only an explicit exit (tray Quit -> app.exit(0)) has a code; window-closed events must not quit the app.
            if code.is_none() {
                api.prevent_exit();
            } else if let Some(st) = handle.try_state::<AppState>() {
                let sup = st.sup.clone();
                tauri::async_runtime::block_on(async move {
                    let _ = tokio::time::timeout(Duration::from_secs(20), async { sup.lock().await.stop_all().await }).await;
                });
            }
        }
    });
}
