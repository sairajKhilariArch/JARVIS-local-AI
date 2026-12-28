use crate::config::Config;
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, Receiver};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

pub struct ChildSession {
    child: Child,
    stdin: Arc<Mutex<ChildStdin>>,
    rx: Receiver<Value>,
    counter: u64,
}

impl ChildSession {
    pub fn spawn(config: &Config) -> Result<ChildSession, String> {
        let python = config.python_path();
        let mut command = Command::new(&python);
        command
            .args(&config.ipc.python_args)
            .arg(&config.path)
            .current_dir(&config.root)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit());

        let mut child = command
            .spawn()
            .map_err(|error| format!("cannot start brain: {error}"))?;

        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| "brain stdin is not available".to_string())?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| "brain stdout is not available".to_string())?;

        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let reader = BufReader::new(stdout);
            for line in reader.lines() {
                match line {
                    Ok(text) => {
                        if text.trim().is_empty() {
                            continue;
                        }
                        match serde_json::from_str::<Value>(&text) {
                            Ok(value) => {
                                if tx.send(value).is_err() {
                                    break;
                                }
                            }
                            Err(_) => eprintln!("body: bad JSON line from brain"),
                        }
                    }
                    Err(_) => break,
                }
            }
        });

        Ok(ChildSession {
            child,
            stdin: Arc::new(Mutex::new(stdin)),
            rx,
            counter: 0,
        })
    }

    pub fn send(&mut self, kind: &str, fields: Value) -> Result<String, String> {
        self.counter += 1;
        let id = format!("r-{}-{}", self.counter, kind);
        let mut object = fields.as_object().cloned().unwrap_or_default();
        object.insert("id".to_string(), Value::String(id.clone()));
        object.insert("type".to_string(), Value::String(kind.to_string()));
        let line = serde_json::to_string(&Value::Object(object))
            .map_err(|error| error.to_string())?;

        let mut stdin = self
            .stdin
            .lock()
            .map_err(|_| "brain stdin lock failed".to_string())?;
        writeln!(stdin, "{}", line).map_err(|error| error.to_string())?;
        stdin.flush().map_err(|error| error.to_string())?;
        Ok(id)
    }

    pub fn recv_timeout(&self, timeout: Duration) -> Option<Value> {
        self.rx.recv_timeout(timeout).ok()
    }

    pub fn try_recv(&self) -> Result<Value, mpsc::TryRecvError> {
        self.rx.try_recv()
    }

    pub fn is_alive(&mut self) -> bool {
        match self.child.try_wait() {
            Ok(None) => true,
            _ => false,
        }
    }

    pub fn kill(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

pub fn make_envelope(kind: &str, id: &str, fields: Value) -> Value {
    let mut object = fields.as_object().cloned().unwrap_or_default();
    object.insert("id".to_string(), Value::String(id.to_string()));
    object.insert("type".to_string(), Value::String(kind.to_string()));
    Value::Object(object)
}

pub fn parse_line(line: &str) -> Result<Value, serde_json::Error> {
    serde_json::from_str(line)
}

pub fn send_to_stdin(
    stdin: &Arc<Mutex<ChildStdin>>,
    kind: &str,
    id: &str,
    fields: Value,
) -> Result<(), String> {
    let message = make_envelope(kind, id, fields);
    let line = serde_json::to_string(&message).map_err(|error| error.to_string())?;
    let mut writer = stdin
        .lock()
        .map_err(|_| "stdin lock failed".to_string())?;
    writeln!(writer, "{}", line).map_err(|error| error.to_string())?;
    writer.flush().map_err(|error| error.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ndjson_roundtrip_and_id_is_kept() {
        let value = make_envelope("tool_result", "call-7", json!({"ok": true}));
        let line = serde_json::to_string(&value).unwrap();
        let back = parse_line(&line).unwrap();
        assert_eq!(back["id"], "call-7");
        assert_eq!(back["type"], "tool_result");
        assert_eq!(back["ok"], true);
        assert_eq!(line.lines().count(), 1);
    }

    #[test]
    fn bad_line_is_an_error_not_a_panic() {
        assert!(parse_line("not json").is_err());
    }
}
