use std::{fs, path::Path};
fn main() {
    // Agent sources live once in agent/ and providers/;
    // copy them into agent/ for bundling instead of tracking duplicates.
    let root = Path::new("../..");
    let agent = Path::new("agent");
    let _ = fs::create_dir_all(agent.join("vendor"));
    for (src, dst) in [
        ("agent/muse_agent.py", "muse_agent.py"),
        ("agent/relay_agent.py", "relay_agent.py"),
        ("agent/e2e.py", "e2e.py"),
        ("agent/live_local.py", "live_local.py"),
        ("agent/permissions.py", "permissions.py"),
        ("agent/stt_local.py", "stt_local.py"),
        ("providers/login.py", "login.py"),
        ("providers/providers.py", "providers.py"),
    ] {
        let _ = fs::copy(root.join(src), agent.join(dst));
        println!("cargo:rerun-if-changed={}", root.join(src).display());
    }
    tauri_build::build()
}
