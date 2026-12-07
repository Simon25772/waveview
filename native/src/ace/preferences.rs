//! ACE display preferences and the S-2021.09 plain-text keymap.
use super::{list, Answer};
use std::{collections::BTreeMap, io::Write, path::Path};

pub(super) const COMMANDS: &[&str] = &[
    "sx_get_preference",
    "sx_set_preference",
    "sx_save_preference",
    "sx_load_preference",
    "sx_get_keybinding",
    "sx_set_keybinding",
    "sx_save_keybinding",
    "sx_load_keybinding",
    "wvs_interface_sequences",
    "wvs_interface_sequence",
];
const SETTINGS: [(&str, &[&str]); 3] = [
    ("grid_brightness", &["normal", "low", "off"]),
    ("signame_align", &["left", "right", "center"]),
    ("gui_font", &["small", "medium", "large"]),
];
const DEFAULT: [(&str, &str, &str); 10] = [
    ("CTRL-H", "General", "menuToggleBrowser"),
    ("CTRL-L", "General", "menuLoadSession"),
    ("CTRL-R", "General", "menuRefreshWaveView"),
    ("CTRL-V", "General", "menuSaveSession"),
    ("CTRL-F1", "General", "RBBarShowHide"),
    ("KEY-R", "Waveform", "menuRedoZoom"),
    ("CTRL-U", "Waveform", "menuUndoZoom"),
    ("CTRL-T", "Waveform", "menuFitAllPanels"),
    ("KEY-F9", "Waveform", "menuJumpCursorForward"),
    ("KEY-B", "Waveform", "menuJumpCursorBackward"),
];

#[derive(Clone)]
struct Binding {
    scope: String,
    phase: String,
    action: String,
}
#[derive(Clone)]
pub(super) struct Preferences {
    values: BTreeMap<String, String>,
    keys: BTreeMap<String, Binding>,
    other_prefs: Vec<String>,
    other_keys: Vec<String>,
}
impl Default for Preferences {
    fn default() -> Self {
        Self {
            values: SETTINGS
                .iter()
                .map(|(k, v)| (k.to_string(), v[0].to_string()))
                .collect(),
            keys: DEFAULT
                .iter()
                .map(|(k, s, a)| {
                    (
                        k.to_string(),
                        Binding {
                            scope: s.to_string(),
                            phase: "DOWN".into(),
                            action: a.to_string(),
                        },
                    )
                })
                .collect(),
            other_prefs: vec![],
            other_keys: vec![],
        }
    }
}
fn sequence(key: &str, phase: &str) -> Result<String, String> {
    let key = key.to_ascii_uppercase();
    let parts: Vec<_> = key.split('-').collect();
    let Some((sym, mods)) = parts.split_last() else {
        return Err("missing key".into());
    };
    if mods.is_empty() {
        return Err("expected KEY- or a modifier".into());
    }
    let mut fields: Vec<&str> = vec![];
    for modifier in mods {
        match *modifier {
            "KEY" => {}
            "CTRL" => fields.push("Control"),
            "SHIFT" => fields.push("Shift"),
            "ALT" => fields.push("Alt"),
            "META" => fields.push(if cfg!(target_os = "macos") {
                "Command"
            } else {
                "Meta"
            }),
            _ => return Err("invalid keyboard modifier".into()),
        }
    }
    let sym = match *sym {
        "LEFT" => "Left".into(),
        "RIGHT" => "Right".into(),
        "HOME" => "Home".into(),
        "END" => "End".into(),
        v if v.len() == 1 && v.as_bytes()[0].is_ascii_alphanumeric() => {
            if fields.contains(&"Shift") {
                v.into()
            } else {
                v.to_ascii_lowercase()
            }
        }
        v if v
            .strip_prefix('F')
            .and_then(|s| s.parse::<u8>().ok())
            .is_some_and(|n| (1..=24).contains(&n) && v == format!("F{n}")) =>
        {
            v.into()
        }
        _ => return Err("unknown shortcut key".into()),
    };
    fields.push(match phase {
        "UP" => "KeyRelease",
        "DOWN" => "KeyPress",
        _ => return Err("expected UP or DOWN".into()),
    });
    fields.push(&sym);
    Ok(format!("<{}>", fields.join("-")))
}
impl Preferences {
    pub(super) fn load_startup(&mut self, path: &Path) -> Answer {
        self.read(path, false)
    }
    fn setting(&mut self, k: &str, v: &str) -> Result<(), String> {
        let (_, choices) = SETTINGS
            .iter()
            .find(|(n, _)| *n == k)
            .ok_or_else(|| format!("unknown preference {k}"))?;
        if !choices.contains(&v) {
            return Err(format!("invalid value {v} for {k}"));
        }
        self.values.insert(k.into(), v.into());
        Ok(())
    }
    fn bind(&mut self, key: &str, spec: &str, scope: Option<&str>) -> Result<(), String> {
        let (phase, action) = spec
            .split_once(':')
            .ok_or("expected UP:action or DOWN:action")?;
        sequence(key, phase)?;
        let (_, default_scope, _) = DEFAULT
            .iter()
            .find(|(_, _, a)| *a == action)
            .ok_or("unsupported keyboard action")?;
        let scope = scope.unwrap_or(default_scope);
        if !["General", "Waveform"].contains(&scope) {
            return Err("unsupported keyboard scope".into());
        }
        self.keys.insert(
            key.to_ascii_uppercase(),
            Binding {
                scope: scope.into(),
                phase: phase.into(),
                action: action.into(),
            },
        );
        Ok(())
    }
    fn key_text(&self, k: &str) -> String {
        self.keys.get(k).map_or_else(String::new, |v| {
            format!(
                "SCOPE:{:<12} {:<10} {}:{:<32}\n",
                v.scope, k, v.phase, v.action
            )
        })
    }
    fn write(&self, path: &Path, keys: bool) -> Answer {
        crate::session::atomic_write(path, |stream| {
            if keys {
                for k in self.keys.keys() {
                    stream.write_all(self.key_text(k).as_bytes())?;
                }
            } else {
                writeln!(stream, "# Waveform Studio")?;
                for (k, _) in SETTINGS {
                    writeln!(stream, "{k} {}", self.values[k])?;
                }
            }
            for row in if keys {
                &self.other_keys
            } else {
                &self.other_prefs
            } {
                writeln!(stream, "{row}")?;
            }
            Ok(())
        })?;
        Ok(String::new())
    }
    fn read(&mut self, path: &Path, keys: bool) -> Answer {
        let raw = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let mut new = self.clone();
        let mut other = vec![];
        for (i, line) in raw.trim_start_matches('\u{feff}').lines().enumerate() {
            let parts: Vec<_> = line.split_whitespace().collect();
            if parts.is_empty() || parts[0].starts_with('#') {
                continue;
            }
            let outcome = if keys {
                if parts.len() < 3 || !parts[0].starts_with("SCOPE:") {
                    Err("expected SCOPE, key, and action".into())
                } else if !DEFAULT
                    .iter()
                    .any(|(_, _, a)| parts[2].split_once(':').is_some_and(|(_, v)| *a == v))
                    || !["SCOPE:General", "SCOPE:Waveform"].contains(&parts[0])
                {
                    other.push(line.into());
                    continue;
                } else {
                    new.bind(parts[1], parts[2], parts[0].strip_prefix("SCOPE:"))
                }
            } else if !new.values.contains_key(parts[0]) {
                other.push(line.into());
                continue;
            } else if let [k, v] = parts[..] {
                new.setting(k, v)
            } else {
                Err("expected a preference and one value".into())
            };
            outcome.map_err(|e| format!("{}:{}: {e}", path.display(), i + 1))?;
        }
        if keys {
            new.other_keys = other;
        } else {
            new.other_prefs = other;
        }
        *self = new;
        Ok(String::new())
    }
    pub(super) fn command(&mut self, args: &[&str]) -> Option<Answer> {
        let cmd = *args.first()?;
        if !COMMANDS.contains(&cmd) {
            return None;
        }
        Some(match args {
            ["sx_get_preference", k] => Ok(self
                .values
                .get(*k)
                .map_or_else(String::new, |v| format!("{k} {v}\n"))),
            ["sx_set_preference", setting] => setting
                .split_once('=')
                .ok_or_else(|| "expected name=value".into())
                .and_then(|(k, v)| self.setting(k, v))
                .map(|()| String::new()),
            ["sx_get_keybinding", key] => Ok(self.key_text(&key.to_ascii_uppercase())),
            ["sx_set_keybinding", key, action] => {
                self.bind(key, action, None).map(|()| String::new())
            }
            ["sx_save_preference" | "sx_save_keybinding", p] => {
                self.write(Path::new(p), cmd.ends_with("keybinding"))
            }
            ["sx_load_preference" | "sx_load_keybinding", p] => {
                self.read(Path::new(p), cmd.ends_with("keybinding"))
            }
            ["wvs_interface_sequences"] => Ok(list(self.keys.iter().map(|(k, b)| {
                list([
                    k.as_str(),
                    b.phase.as_str(),
                    b.scope.as_str(),
                    b.action.as_str(),
                ])
            }))),
            ["wvs_interface_sequence", key, phase] => sequence(key, phase),
            _ => Err(format!("invalid arguments for {cmd}")),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn legacy_rc_and_key_files_roundtrip_without_partial_application() {
        let tmp = tempfile::tempdir().unwrap();
        let rc = tmp.path().join("viewer.rc");
        let keys = tmp.path().join("keys.rc");
        let mut prefs = Preferences::default();
        std::fs::write(
            &rc,
            "\u{feff}# legacy\nsigname_align right\ncoordinate_origin 2\n",
        )
        .unwrap();
        prefs.read(&rc, false).unwrap();
        assert_eq!(prefs.values["signame_align"], "right");
        prefs.write(&rc, false).unwrap();
        assert!(std::fs::read_to_string(&rc)
            .unwrap()
            .contains("coordinate_origin 2\n"));
        std::fs::write(&rc, "gui_font large\nsigname_align invalid\n").unwrap();
        assert!(prefs.read(&rc, false).is_err());
        assert_eq!(prefs.values["gui_font"], "small");
        std::fs::write(
            &keys,
            "SCOPE:Waveform  KEY-F6 UP:menuRedoZoom\nSCOPE:PinPlot KEY-A DOWN:unsupportedFeature\n",
        )
        .unwrap();
        prefs.read(&keys, true).unwrap();
        prefs.write(&keys, true).unwrap();
        assert!(prefs.key_text("KEY-F6").contains("UP:menuRedoZoom"));
        assert!(std::fs::read_to_string(&keys)
            .unwrap()
            .contains("SCOPE:PinPlot KEY-A DOWN:unsupportedFeature"));
    }
}
