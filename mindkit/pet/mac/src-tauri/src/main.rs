// The Mindform desktop pet: a transparent window that shows the web app in `../src`, and a menu-bar item.
// Everything the pet does is in the web app. This file does only what a page cannot do by itself.

use std::time::Duration;

use tauri::{
    image::Image,
    menu::{Menu, MenuItem, PredefinedMenuItem},
    tray::TrayIconBuilder,
    Emitter, Manager, Wry,
};

const TRAY: &str = "pet";

/// The entries of the menu-bar item that follow where the Mindform is: a line that says it, 呼唤 (call it here, from
/// a place where it is not) and 送走 (send it away, from the place where it is).
struct Presence {
    line: MenuItem<Wry>,
    call: MenuItem<Wry>,
    send_off: MenuItem<Wry>,
}

/// Where the cursor is, in the window's own logical coordinates (CSS pixels from its top left corner), also when
/// the cursor is outside the window. The page uses it to let clicks through the empty part of the window.
#[tauri::command]
fn cursor(window: tauri::Window) -> Option<(f64, f64)> {
    let cursor = window.cursor_position().ok()?;
    let origin = window.outer_position().ok()?;
    let scale = window.scale_factor().ok()?;
    // Both are "physical" positions, but on macOS tao scales the cursor by the primary monitor's factor and the
    // window by its own monitor's (tao: platform_impl/macos/util/mod.rs `cursor_position`, window_delegate.rs
    // `outer_position`). Dividing each by its factor gives points in the one global space macOS has.
    let cursor_scale = if cfg!(target_os = "macos") {
        window.primary_monitor().ok()??.scale_factor()
    } else {
        scale
    };
    Some((
        cursor.x / cursor_scale - f64::from(origin.x) / scale,
        cursor.y / cursor_scale - f64::from(origin.y) / scale,
    ))
}

/// The tooltip of the menu-bar item: the Mindform's name and state.
#[tauri::command]
fn set_title(app: tauri::AppHandle, text: String) {
    if let Some(tray) = app.tray_by_id(TRAY) {
        let _ = tray.set_tooltip(Some(text));
    }
}

/// Where the Mindform is, in the menu-bar item: `line` ("Aki 在 phone"); whether 呼唤 can be chosen (only where it
/// is not, and not while a call waits) and what it says (`call_text`: 呼唤, 呼唤中…, 她没有回应); whether 送走 can be
/// chosen (only where it is).
#[tauri::command]
fn set_presence(presence: tauri::State<'_, Presence>, line: String, call: bool, call_text: String, send_off: bool) {
    let _ = presence.line.set_text(line);
    let _ = presence.call.set_text(call_text);
    let _ = presence.call.set_enabled(call);
    let _ = presence.send_off.set_enabled(send_off);
}

/// The device's name, from which the page makes the default name of its place.
#[tauri::command]
fn hostname() -> Option<String> {
    let out = std::process::Command::new("hostname").output().ok()?;
    let name = String::from_utf8(out.stdout).ok()?.trim().to_string();
    (!name.is_empty()).then_some(name)
}

#[tauri::command]
fn quit(app: tauri::AppHandle) {
    app.exit(0);
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            None,
        ))
        .invoke_handler(tauri::generate_handler![cursor, set_title, set_presence, hostname, quit])
        .setup(|app| {
            // No Dock icon and no menu bar of its own: the pet is an accessory. (Info.plist says the same with
            // LSUIElement, which takes effect before this line runs.)
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory);

            // The menu-bar item. The page carries out all entries but "quit": it hears them as the event `pet-menu`.
            // The first line says where the Mindform is; the page sets it, enables 呼唤 where it is not and 送走 where
            // it is.
            let line = MenuItem::with_id(app, "presence", "Mindform", false, None::<&str>)?;
            let call = MenuItem::with_id(app, "call", "呼唤", false, None::<&str>)?;
            let send_off = MenuItem::with_id(app, "sendOff", "送走", false, None::<&str>)?;
            let menu = Menu::with_items(
                app,
                &[
                    &line,
                    &call,
                    &send_off,
                    &PredefinedMenuItem::separator(app)?,
                    &MenuItem::with_id(app, "settings", "设置…", true, None::<&str>)?,
                    &MenuItem::with_id(app, "history", "对话记录", true, None::<&str>)?,
                    &MenuItem::with_id(app, "letters", "信件", true, None::<&str>)?,
                    &MenuItem::with_id(app, "reconnect", "重新连接", true, None::<&str>)?,
                    &PredefinedMenuItem::separator(app)?,
                    &MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?,
                ],
            )?;
            TrayIconBuilder::with_id(TRAY)
                .icon(Image::from_bytes(include_bytes!("../icons/tray.png"))?)
                .icon_as_template(true)
                .tooltip("Mindform")
                .menu(&menu)
                .show_menu_on_left_click(true)
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "quit" => app.exit(0),
                    id => {
                        let _ = app.emit("pet-menu", id);
                    }
                })
                .build(app)?;
            app.manage(Presence { line, call, send_off });

            // PET_DEVTOOLS=1 opens the web inspector (debug builds only; the page has no context menu to ask for it).
            #[cfg(debug_assertions)]
            if std::env::var_os("PET_DEVTOOLS").is_some() {
                if let Some(window) = app.get_webview_window("main") {
                    window.open_devtools();
                }
            }

            // The page shows the window once it has sized and placed it. Should the page fail, show it anyway.
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                std::thread::sleep(Duration::from_secs(4));
                if let Some(window) = handle.get_webview_window("main") {
                    if !window.is_visible().unwrap_or(false) {
                        let _ = window.show();
                    }
                }
            });
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("the pet could not start");
}
