use crate::config::Config;

pub fn speak(text: &str, config: &Config) {
    if !config.tts.enabled {
        return;
    }

    let message = text.trim().to_string();
    if message.is_empty() {
        return;
    }

    std::thread::spawn(move || {
        if let Ok(mut engine) = tts::Tts::default() {
            let _ = engine.speak(message, true);
        }
    });
}
