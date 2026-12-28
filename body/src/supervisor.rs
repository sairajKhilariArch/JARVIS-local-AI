use crate::config::Config;
use crate::ipc::ChildSession;
use serde_json::Value;
use std::time::{Duration, Instant};

#[derive(Debug)]
pub struct RestartPolicy {
    limit: usize,
    window: Duration,
    times: Vec<Instant>,
}

impl RestartPolicy {
    pub fn new(limit: usize, window_s: u64) -> RestartPolicy {
        RestartPolicy {
            limit: limit.max(1),
            window: Duration::from_secs(window_s),
            times: Vec::new(),
        }
    }

    pub fn allow(&mut self, now: Instant) -> bool {
        self.times.retain(|item| now.duration_since(*item) <= self.window);
        if self.times.len() >= self.limit {
            return false;
        }
        self.times.push(now);
        true
    }

    pub fn recent_count(&self, now: Instant) -> usize {
        self.times
            .iter()
            .filter(|item| now.duration_since(**item) <= self.window)
            .count()
    }
}

pub struct Supervisor {
    config: Config,
    child: Option<ChildSession>,
    policy: RestartPolicy,
    pub ready: bool,
}

impl Supervisor {
    pub fn new(config: Config) -> Supervisor {
        let policy = RestartPolicy::new(
            config.ipc.restart_limit,
            config.ipc.restart_window_s,
        );
        Supervisor {
            config,
            child: None,
            policy,
            ready: false,
        }
    }

    pub fn start(&mut self) -> Result<(), String> {
        let mut child = ChildSession::spawn(&self.config)?;
        let deadline = Instant::now() + Duration::from_secs(20);

        loop {
            if Instant::now() >= deadline {
                child.kill();
                return Err("brain did not send ready".to_string());
            }

            match child.recv_timeout(Duration::from_millis(100)) {
                Some(message) => {
                    if message.get("type").and_then(Value::as_str) == Some("ready") {
                        self.child = Some(child);
                        self.ready = true;
                        return Ok(());
                    }
                }
                None => {
                    if !child.is_alive() {
                        child.kill();
                        return Err("brain exited before ready".to_string());
                    }
                }
            }
        }
    }

    pub fn send(&mut self, kind: &str, fields: Value) -> Result<String, String> {
        match self.child.as_mut() {
            Some(child) => child.send(kind, fields),
            None => Err("brain is not running".to_string()),
        }
    }

    pub fn recv_timeout(&mut self, timeout: Duration) -> Option<Value> {
        match self.child.as_ref() {
            Some(child) => child.recv_timeout(timeout),
            None => {
                std::thread::sleep(timeout.min(Duration::from_millis(50)));
                None
            }
        }
    }

    pub fn is_alive(&mut self) -> bool {
        match self.child.as_mut() {
            Some(child) => child.is_alive(),
            None => false,
        }
    }

    pub fn child_exited(&mut self) -> bool {
        match self.child.as_mut() {
            Some(child) => !child.is_alive(),
            None => true,
        }
    }

    pub fn stop(&mut self) {
        if let Some(child) = self.child.as_mut() {
            let _ = child.send("shutdown", serde_json::json!({}));
            child.kill();
        }
        self.child = None;
        self.ready = false;
    }

    pub fn restart(&mut self) -> Result<(), String> {
        if let Some(child) = self.child.as_mut() {
            child.kill();
        }
        self.child = None;
        self.ready = false;

        if !self.policy.allow(Instant::now()) {
            return Err("brain is down".to_string());
        }

        std::thread::sleep(Duration::from_millis(400));
        self.start()
    }

    pub fn policy_mut(&mut self) -> &mut RestartPolicy {
        &mut self.policy
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn restart_policy_allows_three_then_blocks() {
        let mut policy = RestartPolicy::new(3, 60);
        let now = Instant::now();
        assert!(policy.allow(now));
        assert!(policy.allow(now));
        assert!(policy.allow(now));
        assert!(!policy.allow(now));
        assert_eq!(policy.recent_count(now), 3);
    }

    #[test]
    fn restart_policy_forgets_old_failures() {
        let mut policy = RestartPolicy::new(1, 1);
        let old = Instant::now();
        assert!(policy.allow(old));
        let later = old + Duration::from_secs(2);
        assert!(policy.allow(later));
    }

    #[test]
    fn immediate_child_exit_is_reported() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .to_path_buf();
        let mut config = Config::load(&root.join("config.toml")).unwrap();
        config.ipc.python_args = vec![
            "-c".to_string(),
            "import sys; sys.exit(3)".to_string(),
        ];
        let mut supervisor = Supervisor::new(config);
        assert!(supervisor.start().is_err());
    }
}
