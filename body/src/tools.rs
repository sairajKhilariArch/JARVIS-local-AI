use crate::config::Config;
use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

#[derive(Debug)]
pub struct ToolResult {
    pub ok: bool,
    pub output: String,
    pub error: String,
}

impl ToolResult {
    fn ok(output: impl Into<String>) -> ToolResult {
        ToolResult {
            ok: true,
            output: output.into(),
            error: String::new(),
        }
    }

    fn err(error: impl Into<String>) -> ToolResult {
        ToolResult {
            ok: false,
            output: String::new(),
            error: error.into(),
        }
    }
}

pub fn build_youtube_url(query: &str) -> String {
    format!(
        "https://www.youtube.com/results?search_query={}",
        urlencoding::encode(query.trim()).replace("%20", "+")
    )
}

pub fn build_web_url(query: &str) -> String {
    format!(
        "https://www.google.com/search?q={}",
        urlencoding::encode(query.trim()).replace("%20", "+")
    )
}

fn arg_str(args: &Value, key: &str) -> Result<String, ToolResult> {
    args.get(key)
        .and_then(Value::as_str)
        .map(|item| item.trim().to_string())
        .filter(|item| !item.is_empty())
        .ok_or_else(|| ToolResult::err(format!("missing '{key}'")))
}

fn valid_url(value: &str) -> bool {
    let lowered = value.to_lowercase();
    (lowered.starts_with("http://") || lowered.starts_with("https://"))
        && !lowered.contains('\\')
        && !lowered.starts_with("file:")
}

fn open_in_brave(config: &Config, url: &str) -> Result<(), String> {
    for candidate in config.app_paths("brave") {
        let exists = Path::new(&candidate).exists();
        let is_path = candidate.contains('/') || candidate.contains('\\');
        if exists || !is_path {
            let mut command = Command::new(&candidate);
            command.arg(url);
            if command.spawn().is_ok() {
                return Ok(());
            }
        }
    }
    open::that(url).map_err(|error| error.to_string())
}

fn open_app(config: &Config, name: &str) -> ToolResult {
    let key = name.trim().to_lowercase().replace(' ', "_");
    let allowed: Vec<String> = config
        .apps
        .allowed
        .iter()
        .map(|item| item.to_lowercase().replace(' ', "_"))
        .collect();
    if !allowed.iter().any(|item| item == &key) {
        return ToolResult::err(format!("app '{name}' is not in the allowlist"));
    }

    let candidates = config.app_paths(&key);
    if candidates.is_empty() {
        return ToolResult::err(format!("no path is configured for '{name}'"));
    }

    let mut last_error = String::new();
    for candidate in candidates {
        let is_path = candidate.contains('/') || candidate.contains('\\');
        let result = if is_path && !Path::new(&candidate).exists() {
            continue;
        } else {
            Command::new(&candidate).spawn()
        };

        match result {
            Ok(_) => return ToolResult::ok(format!("Opened {name}.")),
            Err(error) => last_error = error.to_string(),
        }
    }

    ToolResult::err(format!("could not open {name}: {last_error}"))
}

fn folder_path(config: &Config, key: &str) -> Result<PathBuf, ToolResult> {
    let folders = config.folder_map();
    let value = folders
        .get(key)
        .ok_or_else(|| ToolResult::err(format!("folder '{key}' is not configured")))?;
    Ok(PathBuf::from(value))
}

fn safe_folder(config: &Config, key: &str) -> Result<PathBuf, ToolResult> {
    let path = folder_path(config, key)?;
    if !path.is_dir() {
        return Err(ToolResult::err(format!("folder '{key}' does not exist")));
    }
    fs::canonicalize(&path).map_err(|error| ToolResult::err(error.to_string()))
}

pub fn execute<F>(tool: &str, args: &Value, config: &Config, confirm: F) -> ToolResult
where
    F: FnMut(&str) -> bool,
{
    let name = tool.trim().to_lowercase();
    let mut confirm = Some(confirm);

    match name.as_str() {
        "open_app" => match arg_str(args, "name") {
            Ok(value) => open_app(config, &value.to_lowercase()),
            Err(error) => error,
        },
        "open_url" => match arg_str(args, "url") {
            Ok(url) if valid_url(&url) => match open_in_brave(config, &url) {
                Ok(()) => ToolResult::ok(format!("Opened {url}.")),
                Err(error) => ToolResult::err(format!("could not open URL: {error}")),
            },
            Ok(_) => ToolResult::err("only http or https URLs are allowed"),
            Err(error) => error,
        },
        "youtube_search" => match arg_str(args, "query") {
            Ok(query) if !query.to_lowercase().contains("http") => {
                let url = build_youtube_url(&query);
                match open_in_brave(config, &url) {
                    Ok(()) => ToolResult::ok(format!("Opened YouTube search for {query}.")),
                    Err(error) => ToolResult::err(format!("could not open YouTube: {error}")),
                }
            }
            Ok(_) => ToolResult::err("give search words, not a URL"),
            Err(error) => error,
        },
        "web_search" => match arg_str(args, "query") {
            Ok(query) if !query.to_lowercase().contains("http") => {
                let url = build_web_url(&query);
                match open_in_brave(config, &url) {
                    Ok(()) => ToolResult::ok(format!("Opened web search for {query}.")),
                    Err(error) => ToolResult::err(format!("could not open search: {error}")),
                }
            }
            Ok(_) => ToolResult::err("give search words, not a URL"),
            Err(error) => error,
        },
        "open_folder" => match arg_str(args, "folder") {
            Ok(folder) => match folder_path(config, &folder) {
                Ok(path) => match open::that(&path) {
                    Ok(()) => ToolResult::ok(format!("Opened {folder}.")),
                    Err(error) => ToolResult::err(error.to_string()),
                },
                Err(error) => error,
            },
            Err(error) => error,
        },
        "list_folder" => match arg_str(args, "folder") {
            Ok(folder) => match safe_folder(config, &folder) {
                Ok(path) => match fs::read_dir(path) {
                    Ok(entries) => {
                        let mut names: Vec<String> = entries
                            .filter_map(|entry| entry.ok())
                            .filter_map(|entry| entry.file_name().into_string().ok())
                            .collect();
                        names.sort();
                        names.truncate(config.read.max_list_entries);
                        ToolResult::ok(format!(
                            "{}: {}",
                            folder,
                            names.join(", ")
                        ))
                    }
                    Err(error) => ToolResult::err(error.to_string()),
                },
                Err(error) => error,
            },
            Err(error) => error,
        },
        "read_text_file" => {
            let folder = arg_str(args, "folder");
            let file_name = arg_str(args, "name");
            match (folder, file_name) {
                (Ok(folder), Ok(file_name)) => {
                    if file_name.contains('/')
                        || file_name.contains('\\')
                        || file_name == ".."
                    {
                        return ToolResult::err("file name must not contain a path");
                    }
                    match safe_folder(config, &folder) {
                        Ok(root) => {
                            let path = root.join(&file_name);
                            match fs::canonicalize(&path) {
                                Ok(real) if real.starts_with(&root) => {
                                    match fs::metadata(&real) {
                                        Ok(meta)
                                            if meta.len() as usize
                                                > config.read.max_file_bytes =>
                                        {
                                            ToolResult::err("file is too large")
                                        }
                                        Ok(_) => match fs::read_to_string(&real) {
                                            Ok(text) => ToolResult::ok(text),
                                            Err(error) => ToolResult::err(error.to_string()),
                                        },
                                        Err(error) => ToolResult::err(error.to_string()),
                                    }
                                }
                                _ => ToolResult::err("file is outside the fixed folder"),
                            }
                        }
                        Err(error) => error,
                    }
                }
                (Err(error), _) | (_, Err(error)) => error,
            }
        }
        "system_info" => {
            let cpus = std::thread::available_parallelism()
                .map(|value| value.get())
                .unwrap_or(1);
            ToolResult::ok(format!(
                "OS: {}; architecture: {}; logical CPUs: {}",
                std::env::consts::OS,
                std::env::consts::ARCH,
                cpus
            ))
        }
        "wait" => {
            let seconds = args
                .get("seconds")
                .and_then(Value::as_i64)
                .unwrap_or(-1);
            if !(0..=10).contains(&seconds) {
                return ToolResult::err("wait must be between 0 and 10 seconds");
            }
            std::thread::sleep(std::time::Duration::from_secs(seconds as u64));
            ToolResult::ok(format!("Waited {seconds} seconds."))
        }
        "close_app" => {
            let app = match arg_str(args, "name") {
                Ok(value) => value.to_lowercase().replace(' ', "_"),
                Err(error) => return error,
            };
            if !config
                .apps
                .allowed
                .iter()
                .any(|item| item.to_lowercase().replace(' ', "_") == app)
            {
                return ToolResult::err("app is not in the allowlist");
            }
            let approved = confirm.as_mut().map(|check| check(&app)).unwrap_or(false);
            if !approved {
                return ToolResult::err("denied by user");
            }

            let candidates = config.app_paths(&app);
            let executable = candidates
                .first()
                .and_then(|item| Path::new(item).file_name())
                .and_then(|item| item.to_str())
                .unwrap_or(&app)
                .to_string();

            let result = if cfg!(windows) {
                Command::new("taskkill")
                    .args(["/IM", &executable, "/F"])
                    .spawn()
            } else {
                Command::new("pkill").args(["-f", &executable]).spawn()
            };

            match result {
                Ok(_) => ToolResult::ok(format!("Closed {app}.")),
                Err(error) => ToolResult::err(format!("could not close {app}: {error}")),
            }
        }
        _ => ToolResult::err(format!("unknown tool '{name}'")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn config() -> Config {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).parent().unwrap().to_path_buf();
        let mut config = Config::load(&root.join("config.toml")).unwrap();
        config.apps.windows.insert(
            "notepad".to_string(),
            vec!["definitely-not-a-real-program-xyz".to_string()],
        );
        config
    }

    #[test]
    fn youtube_url_comes_from_query() {
        assert_eq!(
            build_youtube_url("hindi songs latest"),
            "https://www.youtube.com/results?search_query=hindi+songs+latest"
        );
    }

    #[test]
    fn file_and_unknown_scheme_are_rejected() {
        let config = config();
        let result = execute("open_url", &json!({"url": "file:///etc/passwd"}), &config, |_| true);
        assert!(!result.ok);
        let result = execute("open_url", &json!({"url": "javascript:alert(1)"}), &config, |_| true);
        assert!(!result.ok);
    }

    #[test]
    fn close_denied_returns_user_error() {
        let config = config();
        let result = execute("close_app", &json!({"name": "notepad"}), &config, |_| false);
        assert!(!result.ok);
        assert_eq!(result.error, "denied by user");
    }

    #[test]
    fn unknown_tool_is_rejected_without_action() {
        let config = config();
        let result = execute("delete", &json!({}), &config, |_| true);
        assert!(!result.ok);
    }
}
