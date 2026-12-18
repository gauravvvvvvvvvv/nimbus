// Freefall Windows shell: zero-manual-setup supervisor.
// The installer lays down shell + brain + client + planner agent; on
// first run the shell writes config, starts brain+agent as hidden
// sidecars, and surfaces pairing/confirmation as in-app pills. The
// user never runs a script, edits config.toml, or approves in a
// terminal. Built on Windows with `npm run tauri build`.
// Windows-only paths (Credential Manager, autostart, WASAPI) are
// untested until the laptop build; see packaging/ZERO-SETUP.md.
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

#[tauri::command]
fn planner_url(state: State<Sidecars>) -> Result<String, String> {
    if !running(&state.agent) { return Err("Nimbus helper is offline".into()); }
    Ok(format!("http://{}",agent_addr()))
}
const BRAIN_ADDR: &str = "127.0.0.1:8765";
/// Placeholder until the Cloudflare relay is deployed. Override with
/// FREEFALL_RELAY_URL env or ~/.freefall/relay-url.txt (one line).
/// The relay agent dials OUT to this; no inbound ports/firewall.
const RELAY_URL_DEFAULT: &str = "wss://freefall-relay.mail-518.workers.dev";

#[derive(Default)]
struct Sidecars {
    brain: Mutex<Option<Child>>,
    agent: Mutex<Option<Child>>,
    relay: Mutex<Option<Child>>,
}

fn owner_secret() -> &'static str {
    static SECRET: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    SECRET.get_or_init(|| uuid::Uuid::new_v4().to_string())
}

impl Drop for Sidecars {
    fn drop(&mut self) {
        let _ = http(agent_addr(), "POST", "/muse/stop", Some("{}"));
        for slot in [&self.relay, &self.agent, &self.brain] {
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

fn config_path() -> PathBuf {
    let home = std::env::var("USERPROFILE").unwrap_or_default();
    PathBuf::from(home).join(".config").join("freefall").join("config.toml")
}

fn http(addr: &str, method: &str, path: &str, body: Option<&str>) -> Result<String, String> {
    let mut s = TcpStream::connect(addr).map_err(|e| e.to_string())?;
    s.set_read_timeout(Some(Duration::from_secs(if path == "/muse/model" { 90 } else { 4 }))).ok();
    let payload = body.unwrap_or("");
    write!(
        s,
        "{method} {path} HTTP/1.0\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{payload}",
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
        .or_else(|_| std::env::var("HOME")).unwrap_or_default();
    PathBuf::from(home).join(".freefall").join("logs")
        .join(format!("{name}.log"))
}

/// Sidecars log to ~/.freefall/logs/<name>.log (append). A crashed
/// relay/agent/brain must be diagnosable from Doctor, never silent.
#[cfg(windows)]
fn supervise(child: &Child) -> Result<(), String> {
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::System::JobObjects::*;
    static JOB: std::sync::OnceLock<usize> = std::sync::OnceLock::new();
    // Keep the only job handle in Nimbus. Windows closes it even on a crash.
    unsafe {
        let job = *JOB.get_or_init(|| {
            let h = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if h.is_null() { return 0; }
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            if SetInformationJobObject(h, JobObjectExtendedLimitInformation,
                (&info as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                std::mem::size_of_val(&info) as u32) == 0 {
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
    let open = || std::fs::OpenOptions::new()
        .create(true).append(true).open(&path);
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

/// Write/merge config.toml. Only provider/decider/base_urls lines are
/// owned by the shell; other user lines are preserved. Never writes keys.
#[tauri::command]
fn write_config(provider: String, model: String, base_url: String) -> Result<String, String> {
    let path = config_path();
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let existing = std::fs::read_to_string(&path).unwrap_or_default();
    let mut kept: Vec<&str> = Vec::new();
    let mut in_base = false;
    for line in existing.lines() {
        let t = line.trim();
        if t.starts_with('[') {
            in_base = t == "[base_urls]";
            if in_base {
                continue;
            }
        }
        if in_base || t.starts_with("provider =") || t.starts_with("decider =") {
            continue;
        }
        kept.push(line);
    }
    let spec = if model.is_empty() {
        provider.clone()
    } else {
        format!("{provider}:{model}")
    };
    let mut out = format!("provider = \"{spec}\"\ndecider = \"local\"\n");
    if !base_url.is_empty() {
        out += &format!("\n[base_urls]\nopenai-compatible = \"{base_url}\"\n");
    }
    let rest = kept.join("\n");
    if !rest.trim().is_empty() {
        out += &format!("\n{rest}\n");
    }
    let tmp = path.with_extension("toml.tmp");
    std::fs::write(&tmp, out).map_err(|e| e.to_string())?;
    std::fs::rename(&tmp, &path).map_err(|e| e.to_string())?;
    Ok(path.display().to_string())
}


fn python_path() -> PathBuf {
    let dir = install_dir();
    let upstream = PathBuf::from(r"C:\Program Files\Freefall");
    // Brain python first: relay_agent needs websockets, pinned there.
    [dir.join("brain").join("python").join("python.exe"),
     upstream.join("brain").join("python").join("python.exe")]
        .into_iter().find(|p| p.exists())
        .unwrap_or_else(|| PathBuf::from("python.exe"))
}

fn agent_script(name: &str) -> PathBuf {
    let dir = install_dir();
    let upstream = PathBuf::from(r"C:\Program Files\Freefall");
    [dir.join("agent").join(name), dir.join(name),
     upstream.join("agent").join(name)]
        .into_iter().find(|p| p.exists())
        .unwrap_or_else(|| dir.join("agent").join(name))
}

fn relay_url() -> String {
    if let Ok(u) = std::env::var("FREEFALL_RELAY_URL") {
        if !u.trim().is_empty() {
            return u.trim().to_string();
        }
    }
    let home = std::env::var("USERPROFILE").unwrap_or_default();
    let file = PathBuf::from(home).join(".freefall").join("relay-url.txt");
    if let Ok(u) = std::fs::read_to_string(file) {
        let u = u.trim();
        if !u.is_empty() {
            return u.to_string();
        }
    }
    RELAY_URL_DEFAULT.to_string()
}

#[tauri::command]
fn relay_start(state: State<Sidecars>) -> Result<(), String> {
    if !running(&state.agent) { return Err("Planner is not ready".into()); }
    if running(&state.relay) {
        return Ok(());
    }
    let mut cmd = Command::new(python_path());
    cmd.arg(agent_script("relay_agent.py"))
        .env("FREEFALL_RELAY_URL", relay_url())
        .env("FREEFALL_ALLOWED_MODES", "observe,dry-run,guide,planner,drive")
        .env("MUSE_AGENT_ADDR", agent_addr());
    *state.relay.lock().unwrap() = Some(spawn_logged(cmd, "relay")?);
    Ok(())
}

#[tauri::command]
fn relay_stop(state: State<Sidecars>) {
    if let Some(mut c) = state.relay.lock().unwrap().take() {
        let _ = c.kill();
    }
}

#[tauri::command]
fn agent_start(state: State<Sidecars>, allowed_modes: String) -> Result<(), String> {
    if running(&state.agent) {
        return Ok(());
    }
    let dir = install_dir();
    let mut cmd = Command::new(python_path());
    let script = agent_script("muse_agent.py");
    let ready = std::env::temp_dir().join(format!("nimbus-{}.ready", uuid::Uuid::new_v4()));
    let port = PLANNER.get().and_then(|v| v.split_once(':')).map(|v| v.1).unwrap_or("0");
    cmd.arg(script)
        .env("MUSE_AGENT_PORT", port)
        .env("NIMBUS_READY_FILE", &ready)
        .env("FREEFALL_ALLOWED_MODES", allowed_modes)
        .env("FREEFALL_WINDOWS_BIN", dir.join("bin").join("freefall-windows.exe"))
        .env("FREEFALL_OWNER_SECRET", owner_secret())
        .env("FREEFALL_PAIRING", "in-app"); // approval via shell pill, no terminal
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
        if child.try_wait().ok().flatten().is_some() {break;}
        std::thread::sleep(Duration::from_millis(50));
    }
    let _ = child.kill();
    let _ = child.wait();
    Err("The bundled planner failed to start. See agent.log.".into())
}

#[tauri::command]
fn agent_stop(state: State<Sidecars>) {
    if let Some(mut c) = state.agent.lock().unwrap().take() {
        let _ = c.kill();
    }
}

#[tauri::command]
fn agent_status() -> Result<String, String> {
    http(agent_addr(), "GET", "/muse/status", None)
}

#[tauri::command]
fn brain_start(state: State<Sidecars>) -> Result<(), String> {
    if running(&state.brain) {
        return Ok(());
    }
    let dir = install_dir();
    let upstream = PathBuf::from(r"C:\Program Files\Freefall");
    if dir.join("brain/python/python.exe").exists() { return Ok(()); } // Windows client starts the authenticated brain per task.
    let brain = [dir.join("freefall-brain.cmd"),
                 upstream.join("freefall-brain.cmd")]
        .into_iter().find(|p| p.exists())
        .unwrap_or_else(|| dir.join("freefall-brain.cmd"));
    let cmd = Command::new(brain);
    *state.brain.lock().unwrap() = Some(spawn_logged(cmd, "brain")?);
    Ok(())
}

#[tauri::command]
fn brain_stop(state: State<Sidecars>) {
    if let Some(mut c) = state.brain.lock().unwrap().take() {
        let _ = c.kill();
    }
}

/// Pairing approval from the in-app pill. The agent must expose
/// POST /muse/pairing-decision {id, approve, scopes, ttl_s}; until that
/// endpoint lands this returns the agent's error verbatim (no fake ok).
#[tauri::command]
fn pairing_decide(id: String, approve: bool, scopes: String) -> Result<String, String> {
    let body = serde_json::json!({
        "id": id, "approve": approve, "owner": owner_secret(),
        "scopes": scopes.split(',').map(|s| s.trim()).collect::<Vec<_>>(),
        "ttl_s": 3600
    })
    .to_string();
    http(agent_addr(), "POST", "/muse/pairing-decision", Some(&body))
}

#[tauri::command]
fn pairing_pending() -> Result<String, String> {
    http(agent_addr(), "GET", "/muse/pairing-pending", None)
}

/// First run: config (Muse planner, no key, unless user picked another
/// provider in onboarding), data dirs, sidecars. Idempotent; safe on
/// every launch, which is how upgrades self-heal.
#[tauri::command]
fn setup_first_run(
    state: State<Sidecars>,
    provider: String,
    model: String,
    base_url: String,
) -> Result<String, String> {
    let provider = if provider.is_empty() { "openai-compatible".into() } else { provider };
    let model = if provider == "openai-compatible" && model.is_empty() {
        "muse".into()
    } else {
        model
    };
    let base_url = if base_url.is_empty() {
        "http://127.0.0.1:8795/v1".into()
    } else {
        base_url
    };
    let cfg = if config_path().exists() {
        config_path().display().to_string()
    } else { write_config(provider, model, base_url)? };
    let home = std::env::var("USERPROFILE").unwrap_or_default();
    for sub in [".freefall", ".freefall\\models", ".freefall\\logs"] {
        let _ = std::fs::create_dir_all(PathBuf::from(&home).join(sub));
    }
    let agent = agent_start(state.clone(), "observe,dry-run,guide,planner,drive".into())
        .map_err(|e| format!("agent: {e}"))
        .err();
    let brain = brain_start(state.clone())
        .map_err(|e| format!("brain: {e}")).err();
    let relay = relay_start(state)
        .map_err(|e| format!("relay: {e}")).err();
    Ok(serde_json::json!({
        "config": cfg, "agent_error": agent, "brain_error": brain,
        "relay_error": relay, "relay_url": relay_url(),
        "first_run": true
    })
    .to_string())
}

/// Doctor with auto-fix: restarts dead sidecars, rewrites missing
/// config, then reports. Mic/display probes are Windows-only TODOs
/// reported as such, never as ok.
#[tauri::command]
fn doctor_run(state: State<Sidecars>, auto_fix: bool) -> Result<String, String> {
    let dir = install_dir();
    let mut checks = Vec::new();
    let mut check = |name: &str, ok: bool, fix: &str| {
        checks.push(serde_json::json!({"name": name, "ok": ok, "fix": fix}));
    };
    check("shell installed", dir.join("Freefall.exe").exists(), "reinstall Freefall");
    check(
        "client installed",
        dir.join("bin").join("freefall-windows.exe").exists(),
        "reinstall Freefall",
    );
    check(
        "planner agent installed",
        dir.join("agent").join("muse_agent.py").exists(),
        "reinstall Freefall",
    );
    if !config_path().exists() && auto_fix {
        let _ = write_config("openai-compatible".into(), "muse".into(),
                             "http://127.0.0.1:8795/v1".into());
    }
    check("config written", config_path().exists(), "auto-fix writes Muse planner default");
    if !running(&state.agent) && auto_fix {
        let _ = agent_start(state.clone(), "observe,dry-run,guide,planner,drive".into());
    }
    check("planner agent running", running(&state.agent), "auto-fix restarts sidecar");
    if !running(&state.brain) && auto_fix {
        let _ = brain_start(state.clone());
    }
    check("Brain available", running(&state.brain) || dir.join("brain/python/python.exe").exists(), "Starts with each task");
    check(
        "relay agent installed",
        dir.join("agent").join("relay_agent.py").exists(),
        "reinstall Freefall",
    );
    if !running(&state.relay) && auto_fix {
        let _ = relay_start(state.clone());
    }
    check("relay agent running", running(&state.relay),
          "auto-fix restarts sidecar");
    let relay_tail = std::fs::read_to_string(log_file("relay"))
        .map(|t| t.lines().rev().take(4).collect::<Vec<_>>()
            .into_iter().rev().collect::<Vec<_>>().join(" | "))
        .unwrap_or_else(|_| "no relay.log yet".into());
    check("relay log", running(&state.relay), &relay_tail);
    check("relay python", python_path().exists()
          || python_path().to_string_lossy() == "python.exe",
          &format!("python: {} script: {}",
                   python_path().display(),
                   agent_script("relay_agent.py").display()));
    check("relay url configured",
          !relay_url().contains("REPLACE-ME"),
          "deploy relay, put wss URL in ~/.freefall/relay-url.txt");
    check(
        "brain port reachable",
        TcpStream::connect(BRAIN_ADDR).is_ok(),
        "wait for brain, then re-run",
    );
    check("microphone", false, "Windows WASAPI probe not built yet; check Settings > Privacy > Microphone");
    check("display capture", false, "Graphics Capture probe not built yet");
    Ok(serde_json::json!({"checks": checks}).to_string())
}

#[tauri::command]
fn store_key(vendor: String, key: String) -> Result<(), String> {
    keyring::Entry::new(&format!("Freefall/{vendor}"), "api-key")
        .map_err(|e| e.to_string())?
        .set_password(&key)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn key_present(vendor: String) -> bool {
    keyring::Entry::new(&format!("Freefall/{vendor}"), "api-key")
        .and_then(|e| e.get_password())
        .is_ok()
}

#[tauri::command]
fn delete_key(vendor: String) -> Result<(), String> {
    keyring::Entry::new(&format!("Freefall/{vendor}"), "api-key")
        .map_err(|e| e.to_string())?
        .delete_credential()
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn model_action(mut data: serde_json::Value) -> Result<String,String> {
    tauri::async_runtime::spawn_blocking(move || {
        data["owner"] = serde_json::json!(owner_secret());
        http(agent_addr(), "POST", "/muse/model", Some(&data.to_string()))
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
fn attention(app: tauri::AppHandle, _pairing: bool) { // in-app pill only, no Windows toast
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.set_always_on_top(true);
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.request_user_attention(Some(tauri::UserAttentionType::Critical));
        let _ = w.set_focus();
    }
}

#[tauri::command]
fn pill_size(window: tauri::WebviewWindow, height: u32, sheet: bool) -> Result<(), String> {
    let width = if sheet {444.0} else {246.0};
    let scale = window.scale_factor().map_err(|e|e.to_string())?;
    let pos = window.outer_position().map_err(|e|e.to_string())?;
    let old = window.outer_size().map_err(|e|e.to_string())?;
    let mut left = pos.x + (old.width as i32 - (width * scale) as i32)/2;
    let mut top = pos.y;
    let mut h = height.clamp(96,760) as f64;
    if let Ok(Some(mon)) = window.current_monitor() {
        let a = mon.work_area();
        h = h.min(a.size.height as f64/scale - 16.0);
        // Always centred horizontally on screen, near the top.
        left = a.position.x + (a.size.width as i32 - (width*scale) as i32)/2;
        top = a.position.y + 12;
    }
    window.set_size(tauri::LogicalSize::new(width,h)).map_err(|e|e.to_string())?;
    window.set_position(tauri::PhysicalPosition::new(left,top)).map_err(|e|e.to_string())
}

#[tauri::command]
fn centre_main_window(window: &tauri::WebviewWindow) {
    // Fixed equal margins left and right: window centred on the
    // monitor work area, near the top. Set once, never drifts.
    if let Ok(Some(mon)) = window.current_monitor() {
        let scale = window.scale_factor().unwrap_or(1.0);
        let a = mon.work_area();
        let width = 246.0;
        let left = a.position.x + (a.size.width as i32 - (width * scale) as i32) / 2;
        let _ = window.set_size(tauri::LogicalSize::new(width, 224.0));
        let _ = window.set_position(tauri::PhysicalPosition::new(left, a.position.y + 12));
    }
}
#[tauri::command]
fn drag_pill(window: tauri::WebviewWindow) { let _ = window.start_dragging(); }

#[tauri::command]
fn quit_nimbus(app: tauri::AppHandle) { app.exit(0); }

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
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            None,
        ))
        .invoke_handler(tauri::generate_handler![
            setup_first_run,
            write_config,
            agent_start,
            agent_stop,
            agent_status,
            brain_start,
            brain_stop,
            relay_start,
            relay_stop,
            pill_size, drag_pill, quit_nimbus, planner_url, model_action, pairing_decide, attention,
            pairing_pending,
            doctor_run,
            store_key,
            key_present,
            delete_key
        ])
        .setup(|app| {
            // Zero-setup: every launch self-heals config + sidecars.
            let state = app.state::<Sidecars>();
            let _ = setup_first_run(
                state,
                "openai-compatible".into(),
                "muse".into(),
                "http://127.0.0.1:8795/v1".into(),
            );
            if let Some(w) = app.get_webview_window("main") {
                centre_main_window(&w);
                w.show()?;
            }
            // WebView timers may be suspended when minimized. Wake the owner from native code.
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                let mut last = String::new();
                loop {
                    std::thread::sleep(Duration::from_millis(250));
                    let Ok(body) = pairing_pending() else { continue; };
                    let Ok(data) = serde_json::from_str::<serde_json::Value>(&body) else {continue;};
                    if let Some(id) = data["pending"]["id"].as_str() {
                        if id != last {
                            last = id.to_owned();
                            attention(handle.clone(), data["pending"]["source"] == "relay");
                        }
                    }
                }
            });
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
                    "stop" => { let _ = http(agent_addr(), "POST", "/muse/stop", Some("{}")); }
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
                            if w.is_visible().unwrap_or(false) {
                                let _ = w.hide();
                            } else {
                                let _ = w.show();
                                let _ = w.set_focus();
                            }
                        }
                    }
                })
            if let Some(icon) = tray_icon { tray_builder = tray_builder.icon(icon); }
            tray_builder.build(app)?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running Freefall shell");
}
