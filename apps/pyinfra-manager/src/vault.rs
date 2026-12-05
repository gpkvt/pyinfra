//! Integrated vault state and private subprocess transport.
use serde_json::{Value, json};
use std::fmt;
use std::io::Write;
use std::path::Path;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

#[derive(Clone, Default)]
pub struct Private<T>(pub T);

/// Best-effort clearing of owned buffers before release. Volatile writes prevent
/// the compiler from eliminating the overwrite. GUI and OS copies are outside
/// this guarantee.
fn wipe_bytes(bytes: &mut [u8]) {
    for byte in bytes {
        // SAFETY: each byte is valid, exclusively borrowed writable memory.
        unsafe { std::ptr::write_volatile(byte, 0) };
    }
    std::sync::atomic::compiler_fence(std::sync::atomic::Ordering::SeqCst);
}

fn wipe_string(value: &mut String) {
    // SAFETY: zero bytes are valid UTF-8, and no length or capacity is changed.
    unsafe { wipe_bytes(value.as_mut_vec()) };
    value.clear();
}

fn wipe_value(value: &mut Value) {
    match value {
        Value::String(text) => wipe_string(text),
        Value::Array(values) => values.iter_mut().for_each(wipe_value),
        Value::Object(values) => {
            for (mut key, mut value) in std::mem::take(values) {
                wipe_string(&mut key);
                wipe_value(&mut value);
            }
        }
        _ => {}
    }
    *value = Value::Null;
}

#[derive(Clone, Default)]
pub struct SecretText(pub String);

impl fmt::Debug for SecretText {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("[private vault data]")
    }
}

impl SecretText {
    pub fn clear(&mut self) {
        wipe_string(&mut self.0);
    }
}

impl Drop for SecretText {
    fn drop(&mut self) {
        self.clear();
    }
}

impl<T> fmt::Debug for Private<T> {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("[private vault data]")
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum CacheMode {
    Never,
    #[default]
    Idle,
    Session,
}

impl CacheMode {
    pub fn from_index(index: usize) -> Self {
        match index {
            0 => Self::Never,
            2 => Self::Session,
            _ => Self::Idle,
        }
    }

    pub fn index(self) -> usize {
        match self {
            Self::Never => 0,
            Self::Idle => 1,
            Self::Session => 2,
        }
    }
}

#[derive(Default)]
pub struct VaultSession {
    pub mode: CacheMode,
    pub password: SecretText,
    pub document: Option<Value>,
    pub revision: String,
    pub search: String,
    pub selected: Option<String>,
    pub expanded: std::collections::BTreeSet<String>,
    pub input: SecretText,
    pub revealed: bool,
    pub dirty: bool,
    pub new_key: String,
    pub epoch: u64,
    pub timeout_index: usize,
    activity: Option<Instant>,
}

impl Drop for VaultSession {
    fn drop(&mut self) {
        if let Some(document) = &mut self.document {
            wipe_value(document);
        }
    }
}

impl VaultSession {
    pub fn lock(&mut self) {
        let mode = self.mode;
        let epoch = self.epoch.wrapping_add(1);
        let timeout_index = self.timeout_index;
        let mut locked = Self::default();
        locked.mode = mode;
        locked.epoch = epoch;
        locked.timeout_index = timeout_index;
        *self = locked;
    }

    pub fn touch(&mut self) {
        self.activity = Some(Instant::now());
    }

    pub fn remaining(&self) -> Option<Duration> {
        if self.mode == CacheMode::Session {
            return None;
        }
        self.activity.map(|last| {
            Duration::from_secs([900, 300, 1800, 3600][self.timeout_index.min(3)])
                .saturating_sub(last.elapsed())
        })
    }

    pub fn set_timeout(&mut self, index: usize) {
        self.timeout_index = index.min(3);
        self.touch();
    }

    pub fn has_unsaved(&self) -> bool {
        self.dirty
            || (self.revealed
                && self
                    .selected
                    .as_ref()
                    .and_then(|path| self.document.as_ref()?.pointer(path))
                    .is_some_and(|value| {
                        serde_json::to_string(value).ok().as_deref() != Some(self.input.0.as_str())
                    }))
    }

    pub fn set_mode(&mut self, mode: CacheMode) {
        self.mode = mode;
        if mode == CacheMode::Never {
            self.password.clear();
        }
        self.touch();
    }

    pub fn accept_unlock(&mut self, mut result: Value) -> Result<(), String> {
        if !result["document"].is_object() {
            return Err("Invalid vault response".into());
        }
        let revision = result["revision"]
            .as_str()
            .ok_or("Missing vault revision")?;
        self.revision = revision.to_owned();
        if let Some(document) = &mut self.document {
            wipe_value(document);
        }
        self.document = Some(result["document"].take());
        self.dirty = false;
        self.selected = None;
        self.expanded = [String::new()].into_iter().collect();
        self.revealed = false;
        self.input.clear();
        self.touch();
        Ok(())
    }

    pub fn select(&mut self, path: String) {
        self.input.clear();
        self.revealed = false;
        self.new_key.clear();
        self.selected = self
            .document
            .as_ref()
            .and_then(|doc| doc.pointer(&path))
            .map(|_| path);
        self.touch();
    }

    pub fn toggle(&mut self, path: String) {
        if !self.expanded.remove(&path) {
            self.expanded.insert(path);
        }
        self.touch();
    }

    pub fn reveal(&mut self) {
        if let Some(value) = self
            .selected
            .as_ref()
            .and_then(|path| self.document.as_ref()?.pointer(path))
        {
            self.input = SecretText(serde_json::to_string(value).unwrap_or_default());
            self.revealed = true;
        }
        self.touch();
    }

    pub fn hide(&mut self) {
        self.input.clear();
        self.revealed = false;
        self.touch();
    }

    pub fn stage(&mut self) -> Result<(), String> {
        let path = self.selected.as_deref().ok_or("Select a value")?;
        if !self.revealed {
            return Err("Reveal the selected value first".into());
        }
        let value: Value = serde_json::from_str(&self.input.0).map_err(|_| "Invalid JSON value")?;
        if value.is_object() || value.is_array() {
            return Err("Edit containers using their individual entries".into());
        }
        let target = self
            .document
            .as_mut()
            .and_then(|doc| doc.pointer_mut(path))
            .ok_or("Invalid selection")?;
        if target.is_object() || target.is_array() {
            return Err("Edit containers using their individual entries".into());
        }
        self.dirty |= *target != value;
        wipe_value(target);
        *target = value;
        self.hide();
        Ok(())
    }

    pub fn add(&mut self, value: Value) -> Result<(), String> {
        let path = self.selected.as_deref().unwrap_or("");
        let target = self
            .document
            .as_mut()
            .and_then(|doc| doc.pointer_mut(path))
            .ok_or("Select a container")?;
        if let Some(object) = target.as_object_mut() {
            let key = self.new_key.trim();
            if key.is_empty() || key.chars().any(char::is_control) || object.contains_key(key) {
                return Err("Enter a unique nonempty key".into());
            }
            object.insert(key.into(), value);
        } else if let Some(array) = target.as_array_mut() {
            array.push(value);
        } else {
            return Err("Select an object or list".into());
        }
        self.expanded.insert(path.to_owned());
        self.new_key.clear();
        self.dirty = true;
        self.touch();
        Ok(())
    }

    pub fn remove(&mut self) -> Result<(), String> {
        let path = self.selected.as_deref().ok_or("Select an entry")?;
        let (parent, key) = path
            .rsplit_once('/')
            .ok_or("Cannot remove the vault root")?;
        let key = key.replace("~1", "/").replace("~0", "~");
        let target = self
            .document
            .as_mut()
            .and_then(|doc| doc.pointer_mut(parent))
            .ok_or("Invalid selection")?;
        if let Some(object) = target.as_object_mut() {
            let mut removed = object.remove(&key).ok_or("Invalid selection")?;
            wipe_value(&mut removed);
        } else if let Some(array) = target.as_array_mut() {
            let index = key.parse::<usize>().map_err(|_| "Invalid selection")?;
            if index >= array.len() {
                return Err("Invalid selection".into());
            }
            wipe_value(&mut array.remove(index));
        } else {
            return Err("Invalid selection".into());
        }
        self.dirty = true;
        self.select(parent.to_owned());
        Ok(())
    }

    pub fn request(&mut self, save: bool) -> Private<Value> {
        let request = if save {
            json!({"action":"save", "password":self.password.0, "revision":self.revision,
                   "document":self.document.as_ref()})
        } else {
            json!({"action":"unlock", "password":self.password.0})
        };
        if self.mode == CacheMode::Never {
            self.password.clear();
        }
        self.touch();
        Private(request)
    }
}

/// Compare an example path with the staged vault without exposing values.
pub fn reference_status(document: &Value, path: &str) -> &'static str {
    let parts: Vec<_> = path.split('.').collect();
    let lookup = |root: &Value, keys: &[&str]| {
        keys.iter()
            .try_fold(root, |value, key| value.get(*key))
            .is_some_and(|value| !value.is_null())
    };
    if lookup(document, &parts) {
        return "present";
    }
    if parts.len() > 2 && parts[0] == "hosts" && lookup(&document["shared"], &parts[2..]) {
        return "shared fallback";
    }
    "not present (may be optional)"
}

pub fn entries(
    document: &Value,
    query: &str,
    expanded: &std::collections::BTreeSet<String>,
) -> Vec<(String, String, bool)> {
    fn walk(
        value: &Value,
        path: &str,
        label: &str,
        query: &str,
        expanded: &std::collections::BTreeSet<String>,
        rows: &mut Vec<(String, String, bool)>,
    ) {
        let container = value.is_object() || value.is_array();
        if path.to_lowercase().contains(query) {
            rows.push((path.to_owned(), label.to_owned(), container));
        }
        if query.is_empty() && !expanded.contains(path) {
            return;
        }
        if let Some(object) = value.as_object() {
            for (key, child) in object {
                let key_path = key.replace('~', "~0").replace('/', "~1");
                walk(
                    child,
                    &format!("{path}/{key_path}"),
                    key,
                    query,
                    expanded,
                    rows,
                );
            }
        } else if let Some(array) = value.as_array() {
            for (index, child) in array.iter().enumerate() {
                walk(
                    child,
                    &format!("{path}/{index}"),
                    &index.to_string(),
                    query,
                    expanded,
                    rows,
                );
            }
        }
    }
    let mut rows = Vec::new();
    walk(
        document,
        "",
        "Vault root",
        &query.trim().to_lowercase(),
        expanded,
        &mut rows,
    );
    rows
}

pub async fn exchange(root: String, mut request: Private<Value>) -> Result<Private<Value>, String> {
    tokio::task::spawn_blocking(move || {
        let mut child = Command::new("python3")
            .args(["-I", "-c", include_str!("../backend/vault.py")])
            .arg(Path::new(&root))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|_| "Cannot start vault backend")?;
        let mut bytes = serde_json::to_vec(&request.0).map_err(|_| "Invalid vault request")?;
        wipe_value(&mut request.0);
        let written = child
            .stdin
            .take()
            .ok_or("Missing vault pipe")?
            .write_all(&bytes);
        wipe_bytes(&mut bytes);
        let mut output = child
            .wait_with_output()
            .map_err(|_| "Vault backend failed")?;
        written.map_err(|_| "Vault request failed")?;
        if !output.status.success() {
            wipe_bytes(&mut output.stdout);
            return Err("Vault backend failed".to_owned());
        }
        let parsed = serde_json::from_slice(&output.stdout);
        wipe_bytes(&mut output.stdout);
        let result: Value = parsed.map_err(|_| "Invalid vault response")?;
        if let Some(error) = result["error"].as_str() {
            return Err(error.to_owned());
        }
        Ok(Private(result))
    })
    .await
    .map_err(|_| "Vault worker failed".to_owned())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn masked_state_edits_nested_entries_and_locks() {
        let mut session = VaultSession::default();
        session
            .accept_unlock(json!({"document":{"shared":{"a/b":["synthetic"]}},"revision":"r"}))
            .unwrap();
        session.select("/shared/a~1b/0".into());
        assert!(session.input.0.is_empty());
        session.reveal();
        session.input.0 = "\"new\"".into();
        session.stage().unwrap();
        assert_eq!(
            session.document.as_ref().unwrap()["shared"]["a/b"][0],
            "new"
        );
        assert!(session.dirty);
        session.select("/shared/a~1b".into());
        session.add(Value::Null).unwrap();
        session.select("/shared/a~1b/0".into());
        session.remove().unwrap();
        assert_eq!(
            session.document.as_ref().unwrap()["shared"]["a/b"],
            json!([null])
        );
        session.password.0 = "synthetic-password".into();
        session.set_mode(CacheMode::Never);
        assert!(session.password.0.is_empty());
        session.lock();
        assert!(session.document.is_none());
        assert!(session.selected.is_none());
        assert!(!session.dirty);
    }

    #[test]
    fn collapsing_containers_does_not_change_document() {
        let data = json!({"hosts":{"node":{"key":"synthetic"}}});
        let mut session = VaultSession::default();
        session
            .accept_unlock(json!({"document":data,"revision":"r"}))
            .unwrap();
        assert_eq!(entries(&data, "", &session.expanded).len(), 2);
        session.toggle("/hosts".into());
        assert_eq!(entries(&data, "", &session.expanded).len(), 3);
        assert_eq!(entries(&data, "key", &session.expanded).len(), 1);
        session.toggle("/hosts".into());
        assert_eq!(entries(&data, "", &session.expanded).len(), 2);
        assert_eq!(session.document.as_ref(), Some(&data));
        assert!(!session.dirty);
    }

    #[test]
    fn reference_status_distinguishes_shared_and_missing() {
        let doc = json!({"shared":{"token":"synthetic"},"hosts":{"node":{"key":true}}});
        assert_eq!(reference_status(&doc, "hosts.node.key"), "present");
        assert_eq!(
            reference_status(&doc, "hosts.node.token"),
            "shared fallback"
        );
        assert_eq!(
            reference_status(&doc, "hosts.node.other"),
            "not present (may be optional)"
        );
    }

    #[test]
    fn clearing_owned_buffers_and_disabling_cache() {
        let mut secret = SecretText("synthetic-value".into());
        secret.clear();
        assert!(secret.0.is_empty());
        let mut value = json!({"nested":["synthetic",{"key":"value"}]});
        wipe_value(&mut value);
        assert!(value.is_null());
        let mut session = VaultSession::default();
        session.set_mode(CacheMode::Never);
        session.password = SecretText("synthetic".into());
        let mut request = session.request(false);
        assert!(session.password.0.is_empty());
        assert_eq!(request.0["password"], "synthetic");
        wipe_value(&mut request.0);
    }

    #[test]
    fn search_and_debug_do_not_expose_values() {
        let data = json!({"shared":{"key":"synthetic-private"}});
        assert!(entries(&data, "synthetic-private", &Default::default()).is_empty());
        assert_eq!(entries(&data, "key", &Default::default()).len(), 1);
        assert!(!format!("{:?}", Private(data)).contains("synthetic-private"));
    }
}
