//! Main COSMIC application model for Pyinfra Manager.
use cosmic::iced::Length;
use cosmic::prelude::*;
use cosmic::widget;
use std::path::PathBuf;

fn repository_root(path: &std::path::Path) -> Result<PathBuf, String> {
    let root = path.canonicalize().map_err(|error| {
        format!(
            "Cannot access project directory {}: {error}",
            path.display()
        )
    })?;
    let required = [
        "deploy.py",
        "inventory.py",
        "pyproject.toml",
        "group_data",
        "tasks",
        "apps/pyinfra-manager/backend/manager.py",
    ];
    let missing: Vec<_> = required
        .iter()
        .filter(|relative| !root.join(relative).exists())
        .copied()
        .collect();
    if !missing.is_empty() {
        return Err(format!(
            "Invalid Pyinfra project ({}). Missing: {}",
            root.display(),
            missing.join(", ")
        ));
    }
    Ok(root)
}
fn backend_script(project: &str) -> Result<(PathBuf, PathBuf), String> {
    let root = repository_root(&PathBuf::from(project))?;
    let script = root.join("apps/pyinfra-manager/backend/manager.py");
    if !script.is_file() {
        return Err(format!("Pyinfra backend not found: {}", script.display()));
    }
    Ok((root, script))
}
fn project_config_file() -> Option<PathBuf> {
    let base = std::env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("HOME").map(|home| PathBuf::from(home).join(".config")))?;
    Some(base.join("pyinfra-manager").join("repository"))
}
fn remember_project(root: &std::path::Path) {
    if let Some(file) = project_config_file()
        && let Some(parent) = file.parent()
        && std::fs::create_dir_all(parent).is_ok()
    {
        let _ = std::fs::write(file, root.display().to_string());
    }
}
fn discover_project() -> Option<PathBuf> {
    let mut candidates = Vec::new();
    if let Some(path) = std::env::var_os("PYINFRA_REPOSITORY") {
        candidates.push(PathBuf::from(path));
    }
    if let Some(file) = project_config_file()
        && let Ok(path) = std::fs::read_to_string(file)
    {
        candidates.push(PathBuf::from(path.trim()));
    }
    if let Ok(path) = std::env::current_dir() {
        candidates.push(path);
    }
    if let Ok(executable) = std::env::current_exe()
        && let Some(parent) = executable.parent()
    {
        candidates.push(parent.to_path_buf());
    }
    for candidate in candidates {
        for ancestor in candidate.ancestors() {
            if let Ok(root) = repository_root(ancestor) {
                return Some(root);
            }
        }
    }
    None
}

use tokio::process::Command;

use cosmic::widget::nav_bar;
use serde_json::Value;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Page {
    Overview,
    Settings,
    Secrets,
    Deploy,
}

impl Page {
    fn commands(self) -> &'static [&'static str] {
        match self {
            Self::Overview => &["overview"],
            Self::Deploy => &["catalog", "targets"],
            Self::Settings => &["settings-catalog"],
            Self::Secrets => &["vault-status"],
        }
    }
}

#[derive(Default)]
struct PageFeedback {
    overview: String,
    settings: String,
    secrets: String,
    deploy: String,
}

impl PageFeedback {
    fn get(&self, page: Page) -> &str {
        match page {
            Page::Overview => &self.overview,
            Page::Settings => &self.settings,
            Page::Secrets => &self.secrets,
            Page::Deploy => &self.deploy,
        }
    }

    fn set(&mut self, page: Page, output: String) {
        *match page {
            Page::Overview => &mut self.overview,
            Page::Settings => &mut self.settings,
            Page::Secrets => &mut self.secrets,
            Page::Deploy => &mut self.deploy,
        } = output;
    }
}

#[derive(Debug, Clone)]
pub enum Message {
    ProjectPathChanged(String),
    OpenCheckout,
    HostSelected(String, bool),
    SelectAllHosts(bool),
    SelectGroup(String, bool),
    SearchHosts(String),
    SelectedHostsOnly(bool),
    SelectMatchingHosts,
    HostPage(usize),
    TaskSelected(String),
    SelectAllTasks,
    ToggleTaskPicker,
    CloseTaskPicker,
    RemoveTask(String),
    SearchTasks(String),
    Preview,
    RequestApply,
    ConfirmApply,
    CancelApply,
    SettingChanged(String, String),
    SaveSettings,
    ListInput(String, cosmic::widget::text_editor::Action),
    EditListItem(String, usize),
    RemoveListItem(String, usize),
    AddListItems(String),
    CancelListEdit(String),
    SearchSettings(String),
    ToggleSettingsGroup(String),
    ResetSettings,
    OpenSettings,
    OpenWorkstationSettings,
    ValidateSettings,
    VaultEdit,
    VaultCreate,
    Loaded(u64, Page, Result<Vec<Value>, String>),
    Finished(Page, Result<String, String>),
}

pub struct AppModel {
    core: cosmic::Core,
    nav: nav_bar::Model,
    page: Page,
    project_path: String,
    checkout: String,
    generation: u64,
    loading: bool,
    running: bool,
    feedback: PageFeedback,
    confirm_apply: bool,
    hosts: Vec<String>,
    selected_hosts: Vec<String>,
    host_groups: std::collections::BTreeMap<String, Vec<String>>,
    host_warnings: Vec<String>,
    host_search: String,
    selected_hosts_only: bool,
    host_page: usize,
    hosts_initialized: bool,
    catalog: Vec<Value>,
    selected: Vec<String>,
    all_tasks: bool,
    search: String,
    picker_open: bool,
    settings: Vec<Value>,
    setting_edits: std::collections::BTreeMap<String, String>,
    list_inputs:
        std::collections::BTreeMap<String, cosmic::widget::text_editor::Content<cosmic::Renderer>>,
    list_editing: std::collections::BTreeMap<String, usize>,
    settings_search: String,
    settings_open: Vec<String>,
    overview: Value,
    vault: Value,
}

fn setting_text(setting: &Value) -> String {
    let value = &setting["value"];
    if value.is_null() {
        String::new()
    } else {
        value
            .as_str()
            .map(str::to_owned)
            .unwrap_or_else(|| value.to_string())
    }
}

fn setting_edit_value(setting: &Value, raw: &str) -> Result<Value, String> {
    let kind = setting["kind"].as_str().unwrap_or("");
    if raw.is_empty() && setting["default"].is_null() {
        return Ok(Value::Null);
    }
    if matches!(kind, "boolean" | "integer" | "list") {
        serde_json::from_str(raw).map_err(|_| format!("Invalid value for {}", setting["label"]))
    } else {
        Ok(Value::String(raw.into()))
    }
}

fn list_items(raw: &str) -> Vec<String> {
    serde_json::from_str(raw).unwrap_or_default()
}

fn apply_list_input(items: &mut Vec<String>, input: &str, editing: Option<usize>) -> bool {
    let mut additions = Vec::new();
    for line in input.lines().map(str::trim).filter(|line| !line.is_empty()) {
        if !additions.iter().any(|item| item == line) {
            additions.push(line.to_owned());
        }
    }
    if additions.is_empty() {
        return false;
    }
    if let Some(index) = editing {
        if index >= items.len() || additions.len() != 1 {
            return false;
        }
        let value = additions.remove(0);
        if items
            .iter()
            .enumerate()
            .any(|(i, item)| i != index && item == &value)
        {
            return false;
        }
        items[index] = value;
    } else {
        for value in additions {
            if !items.contains(&value) {
                items.push(value);
            }
        }
    }
    true
}

fn deployment_args(hosts: &[String], selection: &str, apply: bool) -> Vec<String> {
    let mut args = vec!["run".into()];
    args.extend(hosts.iter().cloned());
    let host_arg_count = args.len();
    for task in selection
        .split(',')
        .map(str::trim)
        .filter(|task| !task.is_empty())
    {
        args.extend(["--task".into(), task.into()]);
    }
    if !selection.is_empty() && args.len() == host_arg_count {
        args.extend(["--task".into(), String::new()]);
    }
    if apply {
        args.push("--apply".into());
    }
    args
}

async fn backend(project: String, args: Vec<String>) -> Result<Value, String> {
    let (root, script) = backend_script(&project)?;
    let output = Command::new("uv")
        .args(["run", "python"])
        .arg(script)
        .args(args)
        .current_dir(root)
        .output()
        .await
        .map_err(|error| error.to_string())?;
    let parsed = serde_json::from_slice::<Value>(&output.stdout);
    if !output.status.success() {
        if let Ok(value) = parsed
            && let Some(stdout) = value.get("stdout").and_then(Value::as_str)
        {
            return Err(format!(
                "Deployment failed.\\n{stdout}\\n{}",
                value["stderr"].as_str().unwrap_or("")
            ));
        }
        let stderr = String::from_utf8_lossy(&output.stderr);
        let message = serde_json::from_str::<Value>(&stderr)
            .ok()
            .and_then(|value| value["error"].as_str().map(str::to_owned));
        return Err(message.unwrap_or_else(|| stderr.into_owned()));
    }
    parsed.map_err(|error| format!("Invalid backend response: {error}"))
}

async fn load_page(project: String, page: Page) -> Result<Vec<Value>, String> {
    let mut values = Vec::new();
    for command in page.commands() {
        values.push(backend(project.clone(), vec![(*command).into()]).await?);
    }
    Ok(values)
}

fn task_path(task: &Value) -> &str {
    task["path"].as_str().unwrap_or("")
}

fn task_label(task: &Value) -> String {
    format!(
        "{} · {}",
        task["group"].as_str().unwrap_or("Other"),
        task["name"].as_str().unwrap_or("Unnamed task")
    )
}

fn task_options<'a>(catalog: &'a [Value], search: &str) -> Vec<&'a Value> {
    let query = search.to_lowercase();
    catalog
        .iter()
        .filter(|task| {
            !task_path(task).is_empty()
                && (task_label(task).to_lowercase().contains(&query)
                    || task["description"]
                        .as_str()
                        .unwrap_or("")
                        .to_lowercase()
                        .contains(&query))
        })
        .collect()
}

async fn open_settings(
    project: String,
    config_file: &'static str,
    config_key: &'static str,
) -> String {
    let (root, script) = match backend_script(&project) {
        Ok(paths) => paths,
        Err(error) => return error,
    };
    remember_project(&root);
    let result = Command::new("uv")
        .args(["run", "python"])
        .arg(&script)
        .arg("init-config")
        .current_dir(&root)
        .output()
        .await;
    match result {
        Ok(output) if output.status.success() => {
            let backup = Command::new("uv")
                .args(["run", "python"])
                .arg(&script)
                .args(["backup-config", config_key])
                .current_dir(&root)
                .output()
                .await;
            match backup {
                Ok(backup) if backup.status.success() => {
                    let backup_info = String::from_utf8_lossy(&backup.stdout);
                    let path = root.join("group_data").join(config_file);
                    match Command::new("xdg-open").arg(path).spawn() {
                        Ok(_) => format!(
                            "Opened {config_file}. A private backup was created first: {backup_info}"
                        ),
                        Err(error) => format!("Backup created, but could not open editor: {error}"),
                    }
                }
                Ok(backup) => format!(
                    "Could not create a settings backup: {}{}",
                    String::from_utf8_lossy(&backup.stdout),
                    String::from_utf8_lossy(&backup.stderr)
                ),
                Err(error) => format!("Could not start the backup operation: {error}"),
            }
        }
        Ok(output) => format!(
            "{}{}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        ),
        Err(error) => format!("Could not initialize settings: {error}"),
    }
}

impl AppModel {
    fn reload(&mut self) -> Task<cosmic::Action<Message>> {
        self.generation += 1;
        let generation = self.generation;
        let page = self.page;
        self.loading = true;
        Task::perform(load_page(self.checkout.clone(), page), move |result| {
            Message::Loaded(generation, page, result)
        })
        .map(cosmic::Action::App)
    }

    fn execute(&mut self, page: Page, args: Vec<String>) -> Task<cosmic::Action<Message>> {
        self.running = true;
        self.feedback.set(page, String::new());
        let project = self.checkout.clone();
        Task::perform(
            async move {
                let value = backend(project, args).await?;
                if let Some(stdout) = value["stdout"].as_str() {
                    Ok(format!(
                        "{stdout}\\n{}",
                        value["stderr"].as_str().unwrap_or("")
                    ))
                } else if let Some(changed) = value["changed"].as_bool() {
                    Ok(if changed {
                        "Settings saved."
                    } else {
                        "No changes needed."
                    }
                    .into())
                } else if value["launched"].as_bool() == Some(true) {
                    Ok("Vault editor opened in a separate terminal.".into())
                } else {
                    Ok("Completed.".into())
                }
            },
            move |result| Message::Finished(page, result),
        )
        .map(cosmic::Action::App)
    }

    fn task_controls(&self) -> Element<'_, Message> {
        let spacing = cosmic::theme::spacing();
        let label = if self.all_tasks {
            "All configured tasks".into()
        } else if self.selected.is_empty() {
            "Choose tasks…".into()
        } else {
            format!("{} selected tasks", self.selected.len())
        };
        let trigger = widget::button::standard(label)
            .width(Length::Fill)
            .on_press_maybe((!self.loading && !self.running).then_some(Message::ToggleTaskPicker));
        let mut picker = widget::popover(trigger)
            .position(widget::popover::Position::Bottom)
            .on_close(Message::CloseTaskPicker);
        if self.picker_open {
            let options = task_options(&self.catalog, &self.search);
            let mut list =
                widget::column::with_capacity(options.len() * 2 + 5).spacing(spacing.space_s);
            if self.search.trim().is_empty() {
                list = list.push(
                    widget::button::standard("All configured tasks")
                        .on_press(Message::SelectAllTasks),
                );
            }
            for group in ["Core", "Optional", "Workstation", "Docker services"] {
                let items: Vec<_> = options
                    .iter()
                    .filter(|task| task["group"].as_str() == Some(group))
                    .collect();
                if items.is_empty() {
                    continue;
                }
                list = list.push(widget::text::heading(group));
                for task in items {
                    let path = task_path(task);
                    let selected = self.selected.iter().any(|item| item == path);
                    let selectable = task["selectable"].as_bool() == Some(true);
                    let name = task["name"].as_str().unwrap_or("Unnamed task");
                    let description = task["description"].as_str().unwrap_or("");
                    let label = if !selectable {
                        format!("{name} (not independently deployable)")
                    } else if selected {
                        format!("{name} (selected)")
                    } else {
                        name.to_owned()
                    };
                    list = list.push(widget::button::standard(label).on_press_maybe(
                        selectable.then(|| Message::TaskSelected(path.to_owned())),
                    ));
                    if !description.is_empty() {
                        list = list.push(widget::text::caption(description));
                    }
                }
            }
            if options.is_empty() {
                list = list.push(widget::text("No matching tasks"));
            }
            let popup = widget::column::with_capacity(3)
                .push(
                    widget::text_input("Search tasks", &self.search).on_input(Message::SearchTasks),
                )
                .push(widget::scrollable(list).height(Length::Fixed(300.0)))
                .push(widget::button::suggested("Done").on_press(Message::CloseTaskPicker))
                .spacing(spacing.space_s)
                .padding(spacing.space_m)
                .width(Length::Fixed(420.0));
            picker = picker.popup(widget::container(popup).class(cosmic::theme::Container::Card));
        }
        let mut section = widget::column::with_capacity(self.selected.len() + 2)
            .push(widget::text::heading("Tasks"))
            .push(picker)
            .spacing(spacing.space_s);
        for path in &self.selected {
            if let Some(task) = self.catalog.iter().find(|task| task_path(task) == path) {
                section = section.push(
                    widget::row::with_capacity(2)
                        .push(widget::text(task_label(task)))
                        .push(
                            widget::button::text("Remove")
                                .on_press(Message::RemoveTask(path.clone())),
                        )
                        .spacing(spacing.space_s),
                );
            }
        }
        section.into()
    }

    fn current_list(&self, id: &str) -> Vec<String> {
        self.settings
            .iter()
            .find(|setting| setting["id"].as_str() == Some(id))
            .map(|setting| {
                let raw = self
                    .setting_edits
                    .get(id)
                    .cloned()
                    .unwrap_or_else(|| setting_text(setting));
                list_items(&raw)
            })
            .unwrap_or_default()
    }

    fn set_list(&mut self, id: String, items: Vec<String>) {
        if let Some(setting) = self
            .settings
            .iter()
            .find(|setting| setting["id"].as_str() == Some(&id))
        {
            if serde_json::json!(items) == setting["value"] {
                self.setting_edits.remove(&id);
            } else {
                self.setting_edits
                    .insert(id, serde_json::json!(items).to_string());
            }
        }
    }

    fn list_control<'a>(&'a self, setting: &'a Value) -> Element<'a, Message> {
        let id = setting["id"].as_str().unwrap_or("");
        let label = setting["label"].as_str().unwrap_or("");
        let spacing = cosmic::theme::spacing();
        let mut chips: Vec<Element<'_, Message>> = Vec::new();
        let items = self.current_list(id);
        for (index, item) in items.into_iter().enumerate() {
            chips.push(
                widget::row::with_capacity(2)
                    .push(
                        widget::button::standard(item)
                            .on_press(Message::EditListItem(id.into(), index)),
                    )
                    .push(
                        widget::button::standard("×")
                            .on_press(Message::RemoveListItem(id.into(), index)),
                    )
                    .into(),
            );
        }
        let mut body = widget::column::with_capacity(5)
            .push(widget::text::heading(label))
            .push(widget::flex_row(chips).spacing(spacing.space_s))
            .spacing(spacing.space_s);
        if let Some(content) = self.list_inputs.get(id) {
            let name = id.to_owned();
            let editing = self.list_editing.contains_key(id);
            body = body
                .push(
                    widget::TextEditor::new(content)
                        .placeholder("One entry per line")
                        .height(Length::Fixed(76.0))
                        .on_action(move |action| Message::ListInput(name.clone(), action)),
                )
                .push(
                    widget::row::with_capacity(2)
                        .push(
                            widget::button::standard(if editing { "Update" } else { "+ Add" })
                                .on_press(Message::AddListItems(id.into())),
                        )
                        .push(
                            widget::button::standard("Cancel")
                                .on_press(Message::CancelListEdit(id.into())),
                        )
                        .spacing(spacing.space_s),
                );
        }
        body.push(widget::text::caption(
            "Click an entry to edit; × removes it. Paste one entry per line.",
        ))
        .into()
    }

    fn setting_control<'a>(&'a self, setting: &'a Value) -> Element<'a, Message> {
        let id = setting["id"].as_str().unwrap_or("");
        let label = setting["label"].as_str().unwrap_or("");
        let description = setting["description"].as_str().unwrap_or("");
        let scope = setting["scope"].as_str().unwrap_or("");
        let kind = setting["kind"].as_str().unwrap_or("");
        let value = self
            .setting_edits
            .get(id)
            .cloned()
            .unwrap_or_else(|| setting_text(setting));
        if kind == "list" && setting["editable"].as_bool() == Some(true) {
            return self.list_control(setting);
        }
        let input: Element<'_, Message> = if setting["editable"].as_bool() != Some(true) {
            widget::text("Use external editor").into()
        } else if kind == "boolean" {
            let name = id.to_owned();
            let choices = vec!["Unset", "Disabled", "Enabled"];
            let selected = match value.as_str() {
                "false" => 1,
                "true" => 2,
                _ => 0,
            };
            widget::dropdown(choices, Some(selected), move |index| {
                Message::SettingChanged(name.clone(), ["", "false", "true"][index].into())
            })
            .into()
        } else if kind == "choice" {
            let name = id.to_owned();
            let mut choices = Vec::new();
            if setting["default"].is_null() {
                choices.push(String::new());
            }
            choices.extend(
                setting["choices"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(|item| item.as_str().map(str::to_owned)),
            );
            let selected = choices.iter().position(|item| item == &value);
            let options = choices.clone();
            widget::dropdown(choices, selected, move |index| {
                Message::SettingChanged(name.clone(), options[index].clone())
            })
            .into()
        } else {
            let name = id.to_owned();
            widget::text_input("", value)
                .on_input(move |value| Message::SettingChanged(name.clone(), value))
                .width(Length::Fill)
                .into()
        };
        widget::column::with_capacity(2)
            .push(widget::settings::item(
                label,
                widget::container(input).width(Length::Fixed(280.0)),
            ))
            .push(widget::text::caption(format!(
                "{} · {}{}",
                scope,
                description,
                if setting["present"].as_bool() == Some(false) {
                    " (not explicitly configured)"
                } else {
                    ""
                }
            )))
            .spacing(cosmic::theme::spacing().space_s)
            .into()
    }

    fn matching_hosts(&self) -> Vec<&String> {
        let query = self.host_search.trim().to_lowercase();
        let selected: std::collections::HashSet<_> = self.selected_hosts.iter().collect();
        let group_matches: std::collections::HashSet<_> = self
            .host_groups
            .iter()
            .filter(|(name, _)| name.to_lowercase().contains(&query))
            .flat_map(|(_, members)| members.iter())
            .collect();
        self.hosts
            .iter()
            .filter(|host| {
                (!self.selected_hosts_only || selected.contains(host))
                    && (host.to_lowercase().contains(&query) || group_matches.contains(host))
            })
            .collect()
    }

    fn host_controls(&self) -> Element<'_, Message> {
        let spacing = cosmic::theme::spacing();
        let mut section = widget::column::with_capacity(12)
            .push(widget::text::heading("Deployment targets"))
            .spacing(spacing.space_s);
        if self.hosts.is_empty() {
            return section
                .push(widget::text("No enabled inventory hosts"))
                .into();
        }
        let selected: std::collections::HashSet<_> = self.selected_hosts.iter().collect();
        section = section.push(
            widget::checkbox(selected.len() == self.hosts.len())
                .label("All enabled hosts")
                .on_toggle(Message::SelectAllHosts),
        );
        let mut groups: Vec<Element<'_, Message>> = Vec::new();
        for (name, members) in &self.host_groups {
            if members.is_empty() {
                continue;
            }
            let checked = members.iter().all(|host| selected.contains(host));
            let name = name.clone();
            groups.push(
                widget::checkbox(checked)
                    .label(format!("{} ({})", name, members.len()))
                    .on_toggle(move |checked| Message::SelectGroup(name.clone(), checked))
                    .into(),
            );
        }
        section = section
            .push(widget::text::heading("Inventory groups"))
            .push(widget::flex_row(groups).spacing(spacing.space_s));
        for warning in &self.host_warnings {
            section = section.push(widget::text::caption(warning));
        }
        section = section
            .push(widget::text::heading("Individual hosts"))
            .push(
                widget::text_input("Filter hostnames or groups…", &self.host_search)
                    .on_input(Message::SearchHosts),
            )
            .push(
                widget::checkbox(self.selected_hosts_only)
                    .label("Selected only")
                    .on_toggle(Message::SelectedHostsOnly),
            )
            .push(
                widget::row::with_capacity(2)
                    .push(
                        widget::button::standard("Select matching")
                            .on_press(Message::SelectMatchingHosts),
                    )
                    .push(
                        widget::button::standard("Clear selection")
                            .on_press(Message::SelectAllHosts(false)),
                    )
                    .spacing(spacing.space_s),
            );
        let matching = self.matching_hosts();
        let pages = matching.len().div_ceil(96).max(1);
        let page = self.host_page.min(pages - 1);
        let mut cells: Vec<Element<'_, Message>> = Vec::new();
        for host in matching.iter().skip(page * 96).take(96) {
            let name = (*host).clone();
            cells.push(
                widget::container(
                    widget::checkbox(selected.contains(host))
                        .label(host.as_str())
                        .on_toggle(move |checked| Message::HostSelected(name.clone(), checked)),
                )
                .width(Length::Fixed(200.0))
                .into(),
            );
        }
        section
            .push(widget::flex_row(cells).spacing(spacing.space_s))
            .push(
                widget::row::with_capacity(3)
                    .push(widget::button::standard("Previous").on_press_maybe(
                        (page > 0).then_some(Message::HostPage(page.saturating_sub(1))),
                    ))
                    .push(widget::text(format!("Page {} of {}", page + 1, pages)))
                    .push(
                        widget::button::standard("Next").on_press_maybe(
                            (page + 1 < pages).then_some(Message::HostPage(page + 1)),
                        ),
                    )
                    .spacing(spacing.space_s),
            )
            .push(widget::text::caption(format!(
                "{} of {} enabled hosts selected · {} matching",
                selected.len(),
                self.hosts.len(),
                matching.len()
            )))
            .into()
    }
}

impl cosmic::Application for AppModel {
    type Executor = cosmic::executor::Default;
    type Flags = ();
    type Message = Message;
    const APP_ID: &'static str = "org.pyinfra.Manager";

    fn core(&self) -> &cosmic::Core {
        &self.core
    }
    fn core_mut(&mut self) -> &mut cosmic::Core {
        &mut self.core
    }

    fn init(core: cosmic::Core, _flags: ()) -> (Self, Task<cosmic::Action<Message>>) {
        let checkout = discover_project()
            .unwrap_or_else(|| std::env::current_dir().unwrap_or_else(|_| PathBuf::from(".")))
            .display()
            .to_string();
        let mut nav = nav_bar::Model::builder().build();
        for (page, label) in [
            (Page::Overview, "Overview"),
            (Page::Settings, "Settings"),
            (Page::Secrets, "Secrets"),
            (Page::Deploy, "Deploy"),
        ] {
            nav.insert().text(label).data(page);
        }
        nav.activate_position(0);
        let mut app = Self {
            core,
            nav,
            page: Page::Overview,
            project_path: checkout.clone(),
            checkout,
            generation: 0,
            loading: false,
            running: false,
            feedback: PageFeedback::default(),
            confirm_apply: false,
            hosts: Vec::new(),
            selected_hosts: Vec::new(),
            host_groups: Default::default(),
            host_warnings: Vec::new(),
            host_search: String::new(),
            selected_hosts_only: false,
            host_page: 0,
            hosts_initialized: false,
            catalog: Vec::new(),
            selected: Vec::new(),
            all_tasks: true,
            search: String::new(),
            picker_open: false,
            settings: Vec::new(),
            setting_edits: Default::default(),
            list_inputs: Default::default(),
            list_editing: Default::default(),
            settings_search: String::new(),
            settings_open: vec!["System".into()],
            overview: Value::Null,
            vault: Value::Null,
        };
        let task = app.reload();
        (app, task)
    }

    fn nav_model(&self) -> Option<&nav_bar::Model> {
        Some(&self.nav)
    }

    fn on_nav_select(&mut self, id: nav_bar::Id) -> Task<cosmic::Action<Message>> {
        self.nav.activate(id);
        if let Some(page) = self.nav.active_data::<Page>().copied() {
            self.page = page;
            self.picker_open = false;
            self.search.clear();
            self.confirm_apply = false;
            return self.reload();
        }
        Task::none()
    }

    fn view(&self) -> Element<'_, Message> {
        let spacing = cosmic::theme::spacing();
        let mut body = widget::column::with_capacity(12)
            .spacing(spacing.space_m)
            .width(Length::Fill);
        let busy = self.running || self.loading;
        match self.page {
            Page::Overview => {
                body = body
                    .push(widget::text::title2("Overview"))
                    .push(widget::text("Pyinfra project"))
                    .push(
                        widget::text_input("Project directory", &self.project_path)
                            .on_input(Message::ProjectPathChanged),
                    )
                    .push(
                        widget::button::suggested("Open project")
                            .on_press_maybe((!self.running).then_some(Message::OpenCheckout)),
                    );
                if let Some(hosts) = self.overview["hosts"].as_array() {
                    body = body
                        .push(widget::text::heading("Infrastructure"))
                        .push(widget::text(format!(
                            "{} enabled inventory hosts · {} task modules",
                            hosts.len(),
                            self.overview["tasks"]
                        )))
                        .push(widget::text(format!(
                            "Host configuration: {}",
                            if self.overview["local_config"].as_bool() == Some(true) {
                                "Present"
                            } else {
                                "Not initialized"
                            }
                        )))
                        .push(widget::text(format!(
                            "Workstation configuration: {}",
                            if self.overview["workstation_config"].as_bool() == Some(true) {
                                "Present"
                            } else {
                                "Not initialized"
                            }
                        )));
                }
            }
            Page::Deploy => {
                body = body
                    .push(widget::text::title2("Deploy"))
                    .push(widget::text(
                        "Choose target hosts and the tasks to run. Preview changes before applying.",
                    ))
                    .push(widget::settings::section().add(self.host_controls()))
                    .push(widget::settings::section().add(self.task_controls()));
                let ready = !busy
                    && !self.selected_hosts.is_empty()
                    && !self.catalog.is_empty()
                    && (self.all_tasks || !self.selected.is_empty());
                body = body.push(
                    widget::row::with_capacity(2)
                        .push(
                            widget::button::suggested("Preview changes")
                                .on_press_maybe(ready.then_some(Message::Preview)),
                        )
                        .push(
                            widget::button::standard("Apply…")
                                .on_press_maybe(ready.then_some(Message::RequestApply)),
                        )
                        .spacing(spacing.space_s),
                );
                if self.confirm_apply {
                    body = body
                        .push(widget::text(format!(
                            "Apply {} to {} selected hosts?",
                            if self.all_tasks {
                                "all configured tasks".into()
                            } else {
                                format!("{} selected tasks", self.selected.len())
                            },
                            self.selected_hosts.len()
                        )))
                        .push(
                            widget::scrollable(widget::text(self.selected_hosts.join("\n")))
                                .height(Length::Fixed(120.0)),
                        )
                        .push(
                            widget::row::with_capacity(2)
                                .push(
                                    widget::button::suggested("Confirm apply")
                                        .on_press_maybe(ready.then_some(Message::ConfirmApply)),
                                )
                                .push(
                                    widget::button::standard("Cancel")
                                        .on_press(Message::CancelApply),
                                )
                                .spacing(spacing.space_s),
                        );
                }
            }
            Page::Settings => {
                body = body
                    .push(widget::text::title2("Settings"))
                    .push(widget::text("Local host and workstation configuration"))
                    .push(
                        widget::text_input("Search settings…", &self.settings_search)
                            .on_input(Message::SearchSettings),
                    );
                let query = self.settings_search.to_lowercase();
                let mut groups = Vec::new();
                for setting in &self.settings {
                    let group = setting["group"].as_str().unwrap_or("");
                    if !groups.contains(&group) {
                        groups.push(group);
                    }
                }
                for group in groups {
                    let matches: Vec<_> = self
                        .settings
                        .iter()
                        .filter(|setting| {
                            setting["group"].as_str() == Some(group)
                                && (query.is_empty()
                                    || ["group", "label", "description", "path"].iter().any(
                                        |key| {
                                            setting[*key]
                                                .as_str()
                                                .unwrap_or("")
                                                .to_lowercase()
                                                .contains(&query)
                                        },
                                    ))
                        })
                        .collect();
                    if matches.is_empty() {
                        continue;
                    }
                    let open =
                        !query.is_empty() || self.settings_open.iter().any(|item| item == group);
                    let mut section = widget::settings::section().add(
                        widget::button::standard(format!(
                            "{} {}",
                            if open { "▾" } else { "▸" },
                            group
                        ))
                        .on_press(Message::ToggleSettingsGroup(group.into())),
                    );
                    if open {
                        for setting in matches {
                            section = section.add(self.setting_control(setting));
                        }
                    }
                    body = body.push(section);
                }
                body = body
                    .push(
                        widget::row::with_capacity(2)
                            .push(
                                widget::button::suggested(format!(
                                    "Save changes ({})",
                                    self.setting_edits.len()
                                ))
                                .on_press_maybe(
                                    (!busy && !self.setting_edits.is_empty())
                                        .then_some(Message::SaveSettings),
                                ),
                            )
                            .push(
                                widget::button::standard("Reset").on_press_maybe(
                                    (!busy && !self.setting_edits.is_empty())
                                        .then_some(Message::ResetSettings),
                                ),
                            )
                            .spacing(spacing.space_s),
                    )
                    .push(widget::text::heading("Advanced configuration"))
                    .push(
                        widget::button::standard("Edit host configuration")
                            .on_press_maybe((!busy).then_some(Message::OpenSettings)),
                    )
                    .push(
                        widget::button::standard("Edit workstation configuration")
                            .on_press_maybe((!busy).then_some(Message::OpenWorkstationSettings)),
                    )
                    .push(
                        widget::button::standard("Validate configuration")
                            .on_press_maybe((!busy).then_some(Message::ValidateSettings)),
                    );
            }
            Page::Secrets => {
                body = body.push(widget::text::title2("Encrypted secrets"));
                let encrypted = self.vault["encrypted"].as_bool();
                let plaintext = self.vault["plaintext"].as_bool();
                body = body.push(widget::text(if plaintext == Some(true) { "Plaintext secrets detected. Resolve this before editing." } else if encrypted == Some(true) { "Encrypted vault available" } else if encrypted == Some(false) { "No encrypted vault found" } else { "Vault status unavailable" }))
                    .push(widget::text("Editing uses GPG in a separate terminal. Opening this page never decrypts secrets."))
                    .push(widget::button::suggested("Edit vault").on_press_maybe((!busy && encrypted == Some(true) && plaintext == Some(false)).then_some(Message::VaultEdit)))
                    .push(widget::button::standard("Create vault").on_press_maybe((!busy && encrypted == Some(false) && plaintext == Some(false)).then_some(Message::VaultCreate)));
            }
        }
        if busy {
            body = body.push(widget::text("Working…"));
        }
        let feedback = self.feedback.get(self.page);
        if self.page == Page::Deploy {
            body = body.push(widget::settings::section().title("Deployment output").add(
                widget::text::monotext(if feedback.is_empty() {
                    "No deployment started."
                } else {
                    feedback
                }),
            ));
        } else if !feedback.is_empty() {
            body = body.push(widget::text(feedback));
        }
        widget::scrollable(body.padding(spacing.space_m))
            .height(Length::Fill)
            .into()
    }

    fn update(&mut self, message: Message) -> Task<cosmic::Action<Message>> {
        if self.running && !matches!(&message, Message::Loaded(..) | Message::Finished(..)) {
            return Task::none();
        }
        match message {
            Message::ProjectPathChanged(path) => self.project_path = path,
            Message::OpenCheckout => match repository_root(&PathBuf::from(&self.project_path)) {
                Ok(root) => {
                    remember_project(&root);
                    self.checkout = root.display().to_string();
                    self.feedback = PageFeedback::default();
                    self.picker_open = false;
                    self.search.clear();
                    self.catalog.clear();
                    self.hosts.clear();
                    self.hosts_initialized = false;
                    self.selected_hosts.clear();
                    self.selected.clear();
                    self.all_tasks = true;
                    self.host_groups.clear();
                    self.host_warnings.clear();
                    self.host_search.clear();
                    self.selected_hosts_only = false;
                    self.host_page = 0;
                    self.settings.clear();
                    self.setting_edits.clear();
                    self.list_inputs.clear();
                    self.list_editing.clear();
                    self.settings_search.clear();
                    self.overview = Value::Null;
                    self.vault = Value::Null;
                    self.confirm_apply = false;
                    return self.reload();
                }
                Err(error) => self.feedback.set(Page::Overview, error),
            },
            Message::HostSelected(host, checked) => {
                if !self.loading && self.hosts.contains(&host) {
                    self.selected_hosts.retain(|item| item != &host);
                    if checked {
                        self.selected_hosts.push(host);
                    }
                    self.confirm_apply = false;
                }
            }
            Message::SelectAllHosts(checked) => {
                if !self.loading {
                    self.selected_hosts = if checked {
                        self.hosts.clone()
                    } else {
                        Vec::new()
                    };
                    self.confirm_apply = false;
                }
            }
            Message::SelectGroup(name, checked) => {
                if !self.loading
                    && let Some(members) = self.host_groups.get(&name)
                {
                    let mut selected: std::collections::BTreeSet<_> =
                        self.selected_hosts.iter().cloned().collect();
                    for host in members {
                        if checked {
                            selected.insert(host.clone());
                        } else {
                            selected.remove(host);
                        }
                    }
                    self.selected_hosts = selected.into_iter().collect();
                    self.confirm_apply = false;
                }
            }
            Message::SearchHosts(query) => {
                self.host_search = query;
                self.host_page = 0;
            }
            Message::SelectedHostsOnly(checked) => {
                self.selected_hosts_only = checked;
                self.host_page = 0;
            }
            Message::HostPage(page) => self.host_page = page,
            Message::SelectMatchingHosts => {
                if !self.loading {
                    let mut selected: std::collections::BTreeSet<_> =
                        self.selected_hosts.iter().cloned().collect();
                    selected.extend(self.matching_hosts().into_iter().cloned());
                    self.selected_hosts = selected.into_iter().collect();
                    self.confirm_apply = false;
                }
            }
            Message::SearchTasks(query) => self.search = query,
            Message::ToggleTaskPicker => {
                self.picker_open = !self.picker_open;
                self.search.clear();
                self.confirm_apply = false;
            }
            Message::CloseTaskPicker => {
                self.picker_open = false;
                self.search.clear();
            }
            Message::SelectAllTasks => {
                self.selected.clear();
                self.all_tasks = true;
                self.confirm_apply = false;
            }
            Message::TaskSelected(path) => {
                if self.catalog.iter().any(|task| {
                    task_path(task) == path && task["selectable"].as_bool() == Some(true)
                }) {
                    self.all_tasks = false;
                    if self.selected.contains(&path) {
                        self.selected.retain(|item| item != &path);
                    } else {
                        self.selected.push(path);
                    }
                    self.confirm_apply = false;
                }
            }
            Message::RemoveTask(path) => {
                self.selected.retain(|item| item != &path);
                self.confirm_apply = false;
            }
            Message::Preview | Message::ConfirmApply => {
                if self.loading
                    || (!self.all_tasks && self.selected.is_empty())
                    || (matches!(message, Message::ConfirmApply) && !self.confirm_apply)
                {
                    return Task::none();
                }
                if !self.selected_hosts.is_empty() {
                    let args = deployment_args(
                        &self.selected_hosts,
                        &self.selected.join(","),
                        matches!(message, Message::ConfirmApply),
                    );
                    self.confirm_apply = false;
                    self.picker_open = false;
                    return self.execute(Page::Deploy, args);
                }
            }
            Message::RequestApply => {
                self.confirm_apply = !self.loading
                    && !self.selected_hosts.is_empty()
                    && (self.all_tasks || !self.selected.is_empty())
            }
            Message::CancelApply => self.confirm_apply = false,
            Message::SettingChanged(name, value) => {
                if let Some(setting) = self
                    .settings
                    .iter()
                    .find(|item| item["id"].as_str() == Some(&name))
                {
                    if value == setting_text(setting) {
                        self.setting_edits.remove(&name);
                    } else {
                        self.setting_edits.insert(name, value);
                    }
                }
            }
            Message::SearchSettings(query) => self.settings_search = query,
            Message::ToggleSettingsGroup(group) => {
                if self.settings_open.contains(&group) {
                    self.settings_open.retain(|item| item != &group);
                } else {
                    self.settings_open.push(group);
                }
            }
            Message::ListInput(id, action) => {
                if let Some(content) = self.list_inputs.get_mut(&id) {
                    content.perform(action);
                }
            }
            Message::EditListItem(id, index) => {
                if let Some(item) = self.current_list(&id).get(index) {
                    self.list_inputs.insert(
                        id.clone(),
                        cosmic::widget::text_editor::Content::with_text(item),
                    );
                    self.list_editing.insert(id, index);
                }
            }
            Message::RemoveListItem(id, index) => {
                let mut items = self.current_list(&id);
                if index < items.len() {
                    items.remove(index);
                    self.list_editing.remove(&id);
                    self.list_inputs.insert(id.clone(), Default::default());
                    self.set_list(id, items);
                }
            }
            Message::AddListItems(id) => {
                if let Some(content) = self.list_inputs.get(&id) {
                    let mut items = self.current_list(&id);
                    if !apply_list_input(
                        &mut items,
                        &content.text(),
                        self.list_editing.get(&id).copied(),
                    ) {
                        self.feedback
                            .set(Page::Settings, "Enter a unique nonempty entry.".into());
                        return Task::none();
                    }
                    self.set_list(id.clone(), items);
                    self.list_editing.remove(&id);
                    self.list_inputs.insert(id, Default::default());
                }
            }
            Message::CancelListEdit(id) => {
                self.list_editing.remove(&id);
                self.list_inputs.insert(id, Default::default());
            }
            Message::ResetSettings => {
                self.setting_edits.clear();
                self.list_editing.clear();
                for content in self.list_inputs.values_mut() {
                    *content = Default::default();
                }
            }
            Message::SaveSettings => {
                if !self.loading && !self.setting_edits.is_empty() {
                    let mut changes = Vec::new();
                    for setting in &self.settings {
                        let id = setting["id"].as_str().unwrap_or("");
                        if let Some(raw) = self.setting_edits.get(id) {
                            match setting_edit_value(setting, raw) {
                                Ok(value) => changes.push(serde_json::json!({
                                    "id": id, "value": value,
                                    "expected": setting["value"], "present": setting["present"],
                                })),
                                Err(error) => {
                                    self.feedback.set(Page::Settings, error);
                                    return Task::none();
                                }
                            }
                        }
                    }
                    return self.execute(
                        Page::Settings,
                        vec![
                            "save-settings".into(),
                            serde_json::json!(changes).to_string(),
                        ],
                    );
                }
            }
            Message::OpenSettings | Message::OpenWorkstationSettings => {
                let (file, key) = if matches!(message, Message::OpenSettings) {
                    ("@local.py", "local")
                } else {
                    ("workstation.py", "workstation")
                };
                self.running = true;
                return Task::perform(open_settings(self.checkout.clone(), file, key), |output| {
                    Message::Finished(Page::Settings, Ok(output))
                })
                .map(cosmic::Action::App);
            }
            Message::ValidateSettings => {
                self.running = true;
                let project = self.checkout.clone();
                return Task::perform(
                    async move {
                        for (key, file) in [
                            ("local", "group_data/@local.py"),
                            ("workstation", "group_data/workstation.py"),
                        ] {
                            backend(
                                project.clone(),
                                vec!["validate-config".into(), key.into(), file.into()],
                            )
                            .await?;
                        }
                        Ok("Both configuration files are valid.".into())
                    },
                    |result| Message::Finished(Page::Settings, result),
                )
                .map(cosmic::Action::App);
            }
            Message::VaultEdit => return self.execute(Page::Secrets, vec!["vault-edit".into()]),
            Message::VaultCreate => {
                return self.execute(Page::Secrets, vec!["vault-create".into()]);
            }
            Message::Loaded(generation, page, result) => {
                if generation != self.generation || page != self.page {
                    return Task::none();
                }
                self.loading = false;
                match result {
                    Ok(values) => match page {
                        Page::Overview => self.overview = values[0].clone(),
                        Page::Deploy => {
                            self.catalog = values[0].as_array().cloned().unwrap_or_default();
                            self.hosts = values[1]["hosts"]
                                .as_array()
                                .into_iter()
                                .flatten()
                                .filter_map(|value| value.as_str().map(str::to_owned))
                                .collect();
                            self.host_groups = serde_json::from_value(values[1]["groups"].clone())
                                .unwrap_or_default();
                            self.host_warnings =
                                serde_json::from_value(values[1]["warnings"].clone())
                                    .unwrap_or_default();
                            self.selected_hosts.retain(|host| self.hosts.contains(host));
                            if !self.hosts_initialized {
                                self.selected_hosts =
                                    self.hosts.first().cloned().into_iter().collect();
                                self.hosts_initialized = true;
                            }
                            if self.selected.iter().any(|path| {
                                !self.catalog.iter().any(|task| {
                                    task_path(task) == path
                                        && task["selectable"].as_bool() == Some(true)
                                })
                            }) {
                                self.selected.clear();
                                self.all_tasks = false;
                                self.feedback.set(page, "Task availability changed. Review the selection before deploying.".into());
                                self.selected_hosts.clear();
                            }
                        }
                        Page::Settings => {
                            if self.setting_edits.is_empty() {
                                self.settings = values[0].as_array().cloned().unwrap_or_default();
                                self.list_inputs = self
                                    .settings
                                    .iter()
                                    .filter(|setting| setting["kind"] == "list")
                                    .filter_map(|setting| {
                                        setting["id"]
                                            .as_str()
                                            .map(|id| (id.to_owned(), Default::default()))
                                    })
                                    .collect();
                                self.list_editing.clear();
                            }
                        }
                        Page::Secrets => self.vault = values[0].clone(),
                    },
                    Err(error) => {
                        if matches!(page, Page::Deploy) {
                            self.hosts.clear();
                            self.host_groups.clear();
                            self.host_warnings.clear();
                            self.selected_hosts.clear();
                        }
                        if page == Page::Settings {
                            self.settings.clear();
                        }
                        if page == Page::Secrets {
                            self.vault = Value::Null;
                        }
                        self.feedback.set(page, error);
                    }
                }
            }
            Message::Finished(page, result) => {
                self.running = false;
                if page == Page::Settings
                    && result.as_ref().is_ok_and(|message| {
                        message == "Settings saved." || message == "No changes needed."
                    })
                {
                    self.setting_edits.clear();
                }
                self.feedback.set(
                    page,
                    result.unwrap_or_else(|error| format!("Error: {error}")),
                );
                if self.page == page && matches!(page, Page::Settings | Page::Secrets) {
                    return self.reload();
                }
            }
        }
        Task::none()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn list_entries_preserve_order_and_quotes() {
        let mut items = vec!["git".to_owned()];
        assert!(apply_list_input(
            &mut items,
            "git\ncurl\nplugin, as:\"command\"",
            None
        ));
        assert_eq!(items, ["git", "curl", "plugin, as:\"command\""]);
        assert!(apply_list_input(&mut items, "htop", Some(1)));
        assert_eq!(items, ["git", "htop", "plugin, as:\"command\""]);
        assert!(!apply_list_input(&mut items, "git", Some(1)));
        assert_eq!(items[1], "htop");
    }

    #[test]
    fn picker_includes_unsafe_tasks_but_filters_names() {
        let catalog = vec![
            serde_json::json!({"path":"tasks/system.py","name":"System","group":"Core","selectable":true}),
            serde_json::json!({"path":"tasks/docker/helper.py","name":"Helper","group":"Docker","selectable":false}),
        ];
        assert_eq!(task_options(&catalog, "").len(), 2);
        assert_eq!(
            task_path(task_options(&catalog, "SYSTEM")[0]),
            "tasks/system.py"
        );
        assert_eq!(
            task_options(&catalog, "Helper")[0]["selectable"].as_bool(),
            Some(false)
        );
    }

    #[test]
    fn selected_task_arguments_never_fall_back_to_full_deployment() {
        assert_eq!(
            deployment_args(&["@local".into()], " , ", false),
            vec!["run", "@local", "--task", ""]
        );
        assert_eq!(
            deployment_args(&["@local".into()], "tasks/system.py", true),
            vec!["run", "@local", "--task", "tasks/system.py", "--apply"]
        );
    }

    #[test]
    fn deployment_arguments_include_every_selected_host() {
        assert_eq!(
            deployment_args(&["@local".into(), "server".into()], "", false),
            vec!["run", "@local", "server"]
        );
    }

    #[test]
    fn feedback_is_scoped_to_the_originating_page() {
        let mut feedback = PageFeedback::default();
        feedback.set(Page::Deploy, "deployment result".into());
        feedback.set(Page::Settings, "validation result".into());
        assert_eq!(feedback.get(Page::Overview), "");
        assert_eq!(feedback.get(Page::Deploy), "deployment result");
        assert_eq!(feedback.get(Page::Settings), "validation result");
    }

    #[test]
    fn repository_root_rejects_an_incomplete_directory() {
        let path =
            std::env::temp_dir().join(format!("pyinfra-manager-incomplete-{}", std::process::id()));
        std::fs::create_dir_all(&path).expect("create test directory");
        let result = repository_root(&path);
        std::fs::remove_dir_all(&path).expect("remove test directory");
        assert!(result.is_err());
        assert!(result.unwrap_err().contains("Invalid Pyinfra project"));
    }

    #[test]
    fn repository_root_accepts_the_required_checkout_layout() {
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .expect("clock after epoch")
            .as_nanos();
        let path = std::env::temp_dir().join(format!(
            "pyinfra-manager-valid-{}-{nonce}",
            std::process::id()
        ));
        for relative in ["group_data", "tasks", "apps/pyinfra-manager/backend"] {
            std::fs::create_dir_all(path.join(relative)).expect("create required directory");
        }
        for relative in [
            "deploy.py",
            "inventory.py",
            "pyproject.toml",
            "apps/pyinfra-manager/backend/manager.py",
        ] {
            std::fs::write(path.join(relative), "").expect("create required file");
        }

        let result = repository_root(&path).expect("valid checkout");
        assert_eq!(result, path.canonicalize().expect("canonical test path"));
        std::fs::remove_dir_all(path).expect("remove test checkout");
    }
}


def test_generic_settings_and_inventory(monkeypatch, tmp_path):
    monkeypatch.setattr(manager, "ROOT", tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    data = tmp_path / "host_data"
    data.mkdir()
    target = data / "node.py"
    source = "feature = True # enable feature\ncustom = {'ratio': 1.5, 'items': ['one']}\npassword = 'synthetic-private-61823'\ncomputed = load()\n"
    target.write_text(source, encoding="utf-8")
    (tmp_path / "inventory.py").write_text("servers = ['node', 'other']\nweb = ['node']\n", encoding="utf-8")
    rows = {row["id"]: row for row in manager.setting_catalog()}
    assert set(rows) == {"host_data/node.py:feature", "host_data/node.py:custom.ratio", "host_data/node.py:custom.items"}
    assert "synthetic-private-61823" not in repr(rows)
    assert rows["host_data/node.py:custom.ratio"]["kind"] == "number"
    assert manager.inventory_targets()["groups"]["web"] == ["node"]
    edit = {"id": "host_data/node.py:custom.ratio", "value": 2.5, "expected": 1.5, "present": True}
    assert manager.save_settings([edit])
    assert target.read_text(encoding="utf-8") == source.replace("1.5", "2.5")
    assert not manager.save_settings([dict(edit, expected=2.5)])
