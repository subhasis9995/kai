//! Keeps the Python server + worker alive: restart with back-off, health checks, graceful stop.
//! Same policy as launcher.Supervisor: back-off 1,2,4..30 s; give up after 5 restarts in 5 minutes;
//! restart a running server whose health probe keeps failing for 45 s.

use crate::api::Api;
use std::collections::HashMap;
use std::path::PathBuf;
use std::process::Stdio;
use std::time::{Duration, Instant};
use tokio::process::{Child, Command};

const MAX_RESTARTS: usize = 5;
const WINDOW: Duration = Duration::from_secs(300);
const UNHEALTHY_AFTER: Duration = Duration::from_secs(45);
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Clone)]
pub struct Launch {
    pub exe: PathBuf,
    pub prefix: Vec<String>,
    pub env: Vec<(String, String)>,
    pub cwd: Option<PathBuf>,
    pub log_dir: PathBuf,
    pub port: u16,
}

#[derive(Debug, Clone, PartialEq)]
pub enum State {
    Running,
    Backoff,
    Failed,
    Stopped,
}

struct Managed {
    args: Vec<String>,
    child: Option<Child>,
    restarts: Vec<Instant>,
    next_at: Instant,
    state: State,
    bad_since: Option<Instant>,
}

pub struct Supervisor {
    launch: Launch,
    api: Api,
    jobs: HashMap<&'static str, Managed>,
}

/// Exponential back-off: 1, 2, 4, ... capped at 30 seconds.
pub fn backoff(recent_restarts: usize) -> Duration {
    Duration::from_secs((1u64 << recent_restarts.min(5)).min(30))
}

/// True when the restart budget is exhausted.
pub fn gave_up(recent_restarts: usize) -> bool {
    recent_restarts >= MAX_RESTARTS
}

impl Supervisor {
    pub fn new(launch: Launch, api: Api) -> Self {
        let mut jobs = HashMap::new();
        for (name, args) in [("serve", vec!["serve".to_string(), "--port".to_string(), launch.port.to_string()]), ("work", vec!["work".to_string()])] {
            jobs.insert(name, Managed { args, child: None, restarts: vec![], next_at: Instant::now(), state: State::Stopped, bad_since: None });
        }
        Self { launch, api, jobs }
    }

    fn spawn(&self, name: &str, args: &[String]) -> std::io::Result<Child> {
        std::fs::create_dir_all(&self.launch.log_dir)?;
        let log = std::fs::OpenOptions::new().create(true).append(true).open(self.launch.log_dir.join(format!("{name}.out")))?;
        let mut cmd = Command::new(&self.launch.exe);
        cmd.args(&self.launch.prefix).args(args).stdin(Stdio::null()).stdout(log.try_clone()?).stderr(log).kill_on_drop(true);
        for (k, v) in &self.launch.env {
            cmd.env(k, v);
        }
        if let Some(cwd) = &self.launch.cwd {
            cmd.current_dir(cwd);
        }
        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW);
        cmd.spawn()
    }

    pub fn start_all(&mut self) {
        let names: Vec<&'static str> = self.jobs.keys().copied().collect();
        for n in names {
            let args = self.jobs[n].args.clone();
            match self.spawn(n, &args) {
                Ok(c) => {
                    let m = self.jobs.get_mut(n).expect("job");
                    m.child = Some(c);
                    m.state = State::Running;
                    log::info!("started {n}");
                }
                Err(e) => log::error!("could not start {n}: {e}"),
            }
        }
    }

    /// One supervision pass (call every ~2 s).
    pub async fn check(&mut self) {
        let healthy = self.api.healthy().await;
        let now = Instant::now();
        let names: Vec<&'static str> = self.jobs.keys().copied().collect();
        for n in names {
            let args = self.jobs[n].args.clone();
            let exited = {
                let m = self.jobs.get_mut(n).expect("job");
                if matches!(m.state, State::Failed | State::Stopped) {
                    continue;
                }
                match m.child.as_mut().map(|c| c.try_wait()) {
                    Some(Ok(None)) => false, // still running
                    _ => true,
                }
            };
            if !exited {
                if n == "serve" {
                    let kill = {
                        let m = self.jobs.get_mut(n).expect("job");
                        if healthy {
                            m.bad_since = None;
                            false
                        } else {
                            let since = *m.bad_since.get_or_insert(now);
                            now.duration_since(since) >= UNHEALTHY_AFTER
                        }
                    };
                    if kill {
                        log::warn!("serve unhealthy for {UNHEALTHY_AFTER:?}: restarting");
                        if let Some(c) = self.jobs.get_mut(n).and_then(|m| m.child.as_mut()) {
                            let _ = c.start_kill();
                        }
                    }
                }
                continue;
            }
            // exited: schedule / perform a restart
            let (state, recent, next_at) = {
                let m = self.jobs.get_mut(n).expect("job");
                m.restarts.retain(|t| now.duration_since(*t) <= WINDOW);
                if m.state == State::Running {
                    m.state = State::Backoff;
                    m.next_at = now + backoff(m.restarts.len());
                    log::warn!("{n} exited; restart in {:?}", backoff(m.restarts.len()));
                }
                (m.state.clone(), m.restarts.len(), m.next_at)
            };
            if state == State::Backoff && now >= next_at {
                if gave_up(recent) {
                    self.jobs.get_mut(n).expect("job").state = State::Failed;
                    log::error!("{n} failed {recent} times in {WINDOW:?}; giving up");
                    continue;
                }
                match self.spawn(n, &args) {
                    Ok(c) => {
                        let m = self.jobs.get_mut(n).expect("job");
                        m.restarts.push(now);
                        m.child = Some(c);
                        m.state = State::Running;
                        m.bad_since = None;
                    }
                    Err(e) => log::error!("restart {n} failed: {e}"),
                }
            }
        }
    }

    #[allow(dead_code)]
    pub fn failed(&self) -> Vec<&'static str> {
        self.jobs.iter().filter(|(_, m)| m.state == State::Failed).map(|(n, _)| *n).collect()
    }

    /// Graceful stop: server frees models/threads first, then the process trees are killed.
    pub async fn stop_all(&mut self) {
        self.api.shutdown().await;
        for (name, m) in self.jobs.iter_mut() {
            m.state = State::Stopped;
            if let Some(mut c) = m.child.take() {
                if let Some(pid) = c.id() {
                    kill_tree(pid);
                }
                let _ = tokio::time::timeout(Duration::from_secs(5), c.wait()).await;
                log::info!("stopped {name}");
            }
        }
    }
}

#[cfg(windows)]
fn kill_tree(pid: u32) {
    use std::os::windows::process::CommandExt;
    let _ = std::process::Command::new("taskkill").args(["/T", "/F", "/PID", &pid.to_string()]).creation_flags(CREATE_NO_WINDOW).output();
}
#[cfg(not(windows))]
fn kill_tree(pid: u32) {
    let _ = std::process::Command::new("kill").args(["-9", &pid.to_string()]).output();
}

/// Start `ollama serve` if nothing answers on its port (best effort; the app works without it).
pub async fn ensure_ollama(host: &str) -> bool {
    let up = || async { matches!(reqwest::Client::new().get(format!("{host}/api/tags")).timeout(Duration::from_secs(2)).send().await, Ok(r) if r.status().is_success()) };
    if up().await {
        return true;
    }
    let mut cmd = std::process::Command::new("ollama");
    cmd.arg("serve").stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    if cmd.spawn().is_err() {
        log::warn!("ollama not installed; local model unavailable");
        return false;
    }
    for _ in 0..15 {
        tokio::time::sleep(Duration::from_secs(1)).await;
        if up().await {
            return true;
        }
    }
    false
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backoff_grows_and_is_capped() {
        assert_eq!(backoff(0), Duration::from_secs(1));
        assert_eq!(backoff(1), Duration::from_secs(2));
        assert_eq!(backoff(3), Duration::from_secs(8));
        assert_eq!(backoff(5), Duration::from_secs(30));
        assert_eq!(backoff(50), Duration::from_secs(30));
    }

    #[test]
    fn gives_up_after_five_restarts() {
        assert!(!gave_up(4));
        assert!(gave_up(5));
    }
}

/// Kill Kai servers/workers left behind by an earlier run (a killed shell leaves its Python children alive). The single-instance
/// plugin guarantees this is the only shell, so any `-m kai serve|work` / `kai-server serve|work` process is stale: it would hold
/// port 8787 with another run's token (the window is then refused) and a second worker would race this one on the same database.
#[cfg(windows)]
pub fn kill_stale_servers() {
    use std::os::windows::process::CommandExt;
    let script = r#"Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '(-m kai|kai-server.*) (serve|work)' -and $_.Name -match '^(python|kai-server).exe$' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"#;
    match std::process::Command::new("powershell").args(["-NoProfile", "-NonInteractive", "-Command", script]).creation_flags(CREATE_NO_WINDOW).output() {
        Ok(_) => log::info!("cleared stale Kai servers"),
        Err(e) => log::warn!("could not clear stale servers: {e}"),
    }
}
#[cfg(not(windows))]
pub fn kill_stale_servers() {
    let _ = std::process::Command::new("pkill").args(["-f", "(-m kai|kai-server) (serve|work)"]).output();
}
