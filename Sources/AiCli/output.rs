use crate::Client;
use regex::Regex;
use std::sync::LazyLock;

const VERSION: &str = r"\d+\.\d+\.\d+(?:[-+][\w.+-]+)?";
static CLAUDE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(&format!(r"(?i)^({VERSION}) \(Claude Code\)$")).unwrap());
static CODEX: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(&format!(r"(?i)^codex-cli ({VERSION})$")).unwrap());
static CLAUDE_UPDATE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(&format!(
    r"(?i)^(?:(?:Successfully )?Updat(?:ing|ed)(?: Claude Code)?(?: from v?{VERSION})? to(?: version)?|(?:Latest|New) version:)\s+v?({VERSION})(?:\.{{1,3}}|…)?$"
)).unwrap()
});
static CODEX_UPDATE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(&format!(
    r"(?i)^(?:==>\s+)?(?:Updating Codex CLI from v?{VERSION} to|Resolved version:)\s+v?({VERSION})$"
)).unwrap()
});
static CONTROL: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?:\x1b\[|\u009b)[0-9;?]*[ -/]*[@-~]|[\x00-\x1f\x7f-\u009f]").unwrap()
});
static PRIVATE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)token|password|bearer |secret|authorization|api[_-]?key|://").unwrap()
});

pub fn clean(line: &str) -> String {
    CONTROL.replace_all(line, "").into_owned()
}

pub fn diagnostic(line: &str) -> String {
    line.chars().take(1024).collect()
}

#[derive(Default)]
pub struct Output(Vec<String>);

impl Output {
    pub fn clear(&mut self) {
        self.0.clear();
    }

    pub fn push(&mut self, line: &str) {
        if self.0.len() == 32 {
            self.0.remove(0);
        }
        self.0.push(line.to_owned());
    }

    pub fn detail(&self) -> String {
        self.0
            .iter()
            .map(|line| diagnostic(line))
            .collect::<Vec<_>>()
            .join("\n")
    }

    pub fn version(&self, client: Client) -> Result<String, String> {
        let pattern = match client {
            Client::Claude => &CLAUDE,
            Client::Codex => &CODEX,
        };
        for line in &self.0 {
            if let Some(found) = pattern.captures(line.trim()) {
                return Ok(found[1].to_owned());
            }
        }
        if self.0.iter().any(|s| s.eq_ignore_ascii_case("MISSING")) {
            return Ok(String::new());
        }
        Err("The client did not report a valid version.".into())
    }

    pub fn candidate(client: Client, line: &str) -> Option<String> {
        let pattern = match client {
            Client::Claude => &CLAUDE_UPDATE,
            Client::Codex => &CODEX_UPDATE,
        };
        pattern
            .captures(line.trim())
            .map(|found| found[1].to_owned())
    }

    pub fn failure(&self, command: &str, code: i32) -> String {
        let mut reason = format!("The {command} command exited with code {code}.");
        if let Some(last) = self.0.last().filter(|s| !PRIVATE.is_match(s)) {
            reason.push(' ');
            reason.extend(last.trim().chars().take(140));
        }
        reason
    }
}
