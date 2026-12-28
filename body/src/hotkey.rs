use global_hotkey::hotkey::{Code, HotKey, Modifiers};
use global_hotkey::{GlobalHotKeyEvent, GlobalHotKeyManager, HotKeyState};
use std::sync::mpsc::Sender;

fn parse(toggle: &str) -> Result<HotKey, String> {
    let mut modifiers = Modifiers::empty();
    let mut code = None;

    for part in toggle.split('+') {
        match part.trim().to_uppercase().as_str() {
            "CONTROL" | "CTRL" => modifiers |= Modifiers::CONTROL,
            "ALT" => modifiers |= Modifiers::ALT,
            "SHIFT" => modifiers |= Modifiers::SHIFT,
            "SUPER" | "META" | "WIN" => modifiers |= Modifiers::SUPER,
            "SPACE" => code = Some(Code::Space),
            other => {
                return Err(format!("unsupported hotkey key: {other}"));
            }
        }
    }

    let code = code.ok_or_else(|| "hotkey needs a key".to_string())?;
    Ok(HotKey::new(Some(modifiers), code))
}

pub fn start(
    toggle: &str,
    tx: Sender<()>,
) -> Result<GlobalHotKeyManager, String> {
    let hotkey = parse(toggle)?;
    let manager = GlobalHotKeyManager::new()
        .map_err(|error| format!("hotkey manager: {error}"))?;
    manager
        .register(hotkey)
        .map_err(|error| format!("hotkey register: {error}"))?;

    std::thread::spawn(move || {
        let receiver = GlobalHotKeyEvent::receiver();

        loop {
            if let Ok(event) = receiver.recv() {
                if event.state == HotKeyState::Pressed {
                    let _ = tx.send(());
                }
            }
        }
    });

    Ok(manager)
}
