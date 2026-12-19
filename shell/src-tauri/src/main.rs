#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{Read, Write};
use std::net::TcpStream;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;
use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    Manager, State,
};

static PLANNER: std::sync::OnceLock<String> = std::sync::OnceLock::new();

fn agent_addr() -> &'static str {
    PLANNER.get().map(String::as_str).unwrap_or("127.0.0.1:0")
}

#[derive(Default)]
struct Sidecars {
    agent: Mutex<Option<Child>>,
}
fn owner_secret() -> &'static str {
    static SECRET: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    SECRET.get_or_init(|| uuid::Uuid::new_v4().to_string())
}

impl Drop for Sidecars {
    fn drop(&mut self) {
        let _ = http(agent_addr(), "POST", "/stop", Some("{}"));
        for slot in [&self.agent] {
            if let Ok(mut guard) = slot.lock() {
                if let Some(mut child) = guard.take() {
                    let _ = child.kill();
                    let _ = child.wait();
                }
            }
        }
    }
}

fn install_dir() -> PathBuf {
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()))
        .unwrap_or_else(|| PathBuf::from(r"C:\Program Files\Freefall"))
}

fn http(addr: &str, method: &str, path: &str, body: Option<&str>) -> Result<String, String> {
    let mut s = TcpStream::connect(addr).map_err(|e| e.to_string())?;
    s.set_read_timeout(Some(Duration::from_secs(if path == "/local" {
        370
    } else {
        4
    })))
    .ok();
    let payload = body.unwrap_or("");
    let secret = owner_secret();
    write!(
        s,
        "{method} {path} HTTP/1.0\r\nHost: localhost\r\nX-Owner: {secret}\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{payload}",
        payload.len()
    )
    .map_err(|e| e.to_string())?;
    let mut out = String::new();
    s.read_to_string(&mut out).map_err(|e| e.to_string())?;
    Ok(out.split("\r\n\r\n").nth(1).unwrap_or("").to_string())
}

fn running(slot: &Mutex<Option<Child>>) -> bool {
    slot.lock()
        .unwrap()
        .as_mut()
        .map(|c| c.try_wait().ok().flatten().is_none())
        .unwrap_or(false)
}

fn log_file(name: &str) -> PathBuf {
    let home = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .unwrap_or_default();
    PathBuf::from(home)
        .join(".freefall")
        .join("logs")
        .join(format!("{name}.log"))
}

#[cfg(windows)]
fn supervise(child: &Child) -> Result<(), String> {
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::System::JobObjects::*;
    static JOB: std::sync::OnceLock<usize> = std::sync::OnceLock::new();
    // Keep the only job handle in Nimbus. Windows closes it even on a crash.
    unsafe {
        let job = *JOB.get_or_init(|| {
            let h = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if h.is_null() {
                return 0;
            }
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            if SetInformationJobObject(
                h,
                JobObjectExtendedLimitInformation,
                (&info as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                std::mem::size_of_val(&info) as u32,
            ) == 0
            {
                windows_sys::Win32::Foundation::CloseHandle(h);
                return 0;
            }
            h as usize
        });
        if job == 0 || AssignProcessToJobObject(job as _, child.as_raw_handle()) == 0 {
            return Err(std::io::Error::last_os_error().to_string());
        }
    }
    Ok(())
}

fn spawn_logged(mut cmd: Command, name: &str) -> Result<Child, String> {
    let path = log_file(name);
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let open = || {
        std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(&path)
    };
    match (open(), open()) {
        (Ok(out), Ok(err)) => {
            cmd.stdout(Stdio::from(out)).stderr(Stdio::from(err));
        }
        _ => {
            cmd.stdout(Stdio::null()).stderr(Stdio::null());
        }
    }
    cmd.stdin(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let mut child = cmd.spawn().map_err(|e| e.to_string())?;
    #[cfg(windows)]
    if let Err(e) = supervise(&child) {
        let _ = child.kill();
        return Err(e);
    }
    Ok(child)
}
fn python_path() -> PathBuf {
    install_dir().join("brain/python/python.exe")
}
fn agent_script(name: &str) -> PathBuf {
    install_dir().join("agent").join(name)
}
fn agent_start(state: State<Sidecars>, allowed_modes: String) -> Result<(), String> {
    if running(&state.agent) {
        return Ok(());
    }
    let dir = install_dir();
    let mut cmd = Command::new(python_path());
    let script = agent_script("desktop.py");
    let ready = std::env::temp_dir().join(format!("nimbus-{}.ready", uuid::Uuid::new_v4()));
    let port = PLANNER
        .get()
        .and_then(|v| v.split_once(':'))
        .map(|v| v.1)
        .unwrap_or("0");
    cmd.arg(script)
        .env("NIMBUS_PORT", port)
        .env("NIMBUS_READY_FILE", &ready)
        .env("FREEFALL_ALLOWED_MODES", allowed_modes)
        .env(
            "FREEFALL_WINDOWS_BIN",
            dir.join("bin").join("freefall-windows.exe"),
        )
        .env("FREEFALL_OWNER_SECRET", owner_secret())
        .env("PYTHONUTF8", "1");
    let mut child = spawn_logged(cmd, "agent")?;
    for _ in 0..200 {
        if let Ok(record) = std::fs::read_to_string(&ready) {
            let _ = std::fs::remove_file(&ready);
            if let Some((pid, value)) = record.split_once(' ') {
                if let Ok(bound) = value.parse::<u16>() {
                    if bound != 0 && pid == child.id().to_string() {
                        let addr = format!("127.0.0.1:{bound}");
                        if PLANNER.get_or_init(|| addr.clone()) == &addr {
                            *state.agent.lock().unwrap() = Some(child);
                            return Ok(());
                        }
                    }
                }
            }
            break;
        }
        if child.try_wait().ok().flatten().is_some() {
            break;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    let _ = child.kill();
    let _ = child.wait();
    Err("The bundled planner failed to start. See agent.log.".into())
}

#[tauri::command]
async fn model_action(mut data: serde_json::Value) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        data["owner"] = serde_json::json!(owner_secret());
        http(agent_addr(), "POST", "/local", Some(&data.to_string()))
    })
    .await
    .map_err(|e| e.to_string())?
}

fn centre_main_window(window: &tauri::WebviewWindow) {
    let Ok(Some(mon)) = window.current_monitor() else {
        return;
    };
    let Ok(outer) = window.outer_size() else {
        return;
    };
    let a = mon.work_area();
    let left = a.position.x + (a.size.width as i32 - outer.width as i32) / 2;
    let top = a.position.y + ((a.size.height as f64) * 0.012).round() as i32;
    let _ = window.set_position(tauri::PhysicalPosition::new(left, top));
}

fn clamp_main_window(window: &tauri::WebviewWindow) {
    let Ok(Some(mon)) = window.current_monitor() else {
        return;
    };
    let Ok(outer) = window.outer_size() else {
        return;
    };
    let Ok(pos) = window.outer_position() else {
        return;
    };
    let a = mon.work_area();
    let max_x = a.position.x + a.size.width as i32 - outer.width as i32;
    let max_y = a.position.y + a.size.height as i32 - outer.height as i32;
    let x = pos.x.clamp(a.position.x, max_x.max(a.position.x));
    let y = pos.y.clamp(a.position.y, max_y.max(a.position.y));
    if x != pos.x || y != pos.y {
        let _ = window.set_position(tauri::PhysicalPosition::new(x, y));
    }
}

#[link(name = "gdi32")]
extern "system" {
    fn CreateRoundRectRgn(l: i32, t: i32, r: i32, b: i32, w: i32, h: i32) -> isize;
    fn CombineRgn(a: isize, b: isize, c: isize, mode: i32) -> i32;
    fn DeleteObject(obj: isize) -> i32;
}
#[link(name = "user32")]
extern "system" {
    fn SetWindowRgn(h: isize, r: isize, redraw: i32) -> i32;
}
#[tauri::command]
fn layout(
    window: tauri::WebviewWindow,
    width: f64,
    height: f64,
    regions: Vec<[f64; 5]>,
) -> Result<(), String> {
    let scale = window.scale_factor().map_err(|e| e.to_string())?;
    window
        .set_size(tauri::LogicalSize::new(width.max(80.0), height.max(60.0)))
        .map_err(|e| e.to_string())?;
    clamp_main_window(&window);
    let hwnd = window.hwnd().map_err(|e| e.to_string())?.0 as isize;
    // The OS excludes all transparent gaps from hit testing, including child WebViews.
    unsafe {
        let mask = CreateRoundRectRgn(0, 0, 0, 0, 0, 0);
        for [x, y, w, h, r] in regions {
            let px = |n: f64| (n * scale).round() as i32;
            let piece = CreateRoundRectRgn(
                px(x),
                px(y),
                px(x + w) + 1,
                px(y + h) + 1,
                px(r * 2.),
                px(r * 2.),
            );
            CombineRgn(mask, mask, piece, 2);
            DeleteObject(piece);
        }
        if SetWindowRgn(hwnd, mask, 1) == 0 {
            DeleteObject(mask);
            return Err("Window layout failed".into());
        }
    }
    Ok(())
}
#[tauri::command]
fn nudge(window: tauri::WebviewWindow, dx: i32, dy: i32) -> Result<(), String> {
    let pos = window.outer_position().map_err(|e| e.to_string())?;
    window
        .set_position(tauri::PhysicalPosition::new(pos.x + dx, pos.y + dy))
        .map_err(|e| e.to_string())?;
    clamp_main_window(&window);
    Ok(())
}
#[tauri::command]
fn quit_nimbus(app: tauri::AppHandle) {
    app.exit(0);
}
fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.show();
                let _ = w.unminimize();
                let _ = w.set_focus();
            }
        }))
        .manage(Sidecars::default())
        .invoke_handler(tauri::generate_handler![layout, nudge, model_action, quit_nimbus])
        .setup(|app| {
            let state = app.state::<Sidecars>();
            agent_start(state, "drive".into()).map_err(std::io::Error::other)?;
            if let Some(w) = app.get_webview_window("main") {
                centre_main_window(&w);
                w.show()?;
            }
            let show = MenuItem::with_id(app, "show", "Open Nimbus", true, None::<&str>)?;
            let stop = MenuItem::with_id(app, "stop", "Stop task (Esc twice)", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &stop, &quit])?;
            let tray_icon = app.default_window_icon().cloned();
            let mut tray_builder = TrayIconBuilder::new()
                .tooltip("Nimbus")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                    }
                    "stop" => {
                        let _ = http(agent_addr(), "POST", "/stop", Some("{}"));
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let tauri::tray::TrayIconEvent::Click {
                        button: tauri::tray::MouseButton::Left,
                        button_state: tauri::tray::MouseButtonState::Up,
                        ..
                    } = event
                    {
                        if let Some(w) = tray.app_handle().get_webview_window("main") {
                            {
                                let _ = w.show();
                                let _ = w.set_focus();
                            }
                        }
                    }
                });
            if let Some(icon) = tray_icon {
                tray_builder = tray_builder.icon(icon);
            }
            tray_builder.build(app)?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running Nimbus");
}
