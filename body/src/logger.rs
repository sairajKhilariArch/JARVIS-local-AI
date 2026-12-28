use serde_json::{json, Value};
use std::fs::OpenOptions;
use std::io::Write;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Clone)]
pub struct Logger {
    pub path: PathBuf,
}

impl Logger {
    pub fn new(dir: &PathBuf, file: &str) -> Logger {
        let _ = std::fs::create_dir_all(dir);
        Logger {
            path: dir.join(file),
        }
    }

    pub fn log(&self, task_id: &str, event: &str, fields: Value) {
        let mut record = json!({
            "ts": SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|item| item.as_secs_f64())
                .unwrap_or(0.0),
            "task_id": task_id,
            "event": event,
        });

        if let Some(map) = record.as_object_mut() {
            if let Value::Object(fields) = fields {
                for (key, value) in fields {
                    map.insert(key, value);
                }
            }
        }

        let result = (|| -> std::io::Result<()> {
            let mut file = OpenOptions::new()
                .create(true)
                .append(true)
                .open(&self.path)?;
            writeln!(
                file,
                "{}",
                serde_json::to_string(&record).unwrap_or_default()
            )?;
            file.flush()
        })();

        if result.is_err() {
            eprintln!("log write failed");
        }
    }
}
