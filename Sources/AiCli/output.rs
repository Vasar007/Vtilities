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
pub struct Output {
    lines: Vec<String>,
    version: Option<String>,
    missing: bool,
}

impl Output {
    pub fn clear(&mut self) {
        self.lines.clear();
        self.version = None;
        self.missing = false;
    }

    pub fn push(&mut self, line: &str) {
        if self.lines.len() == 32 {
            self.lines.remove(0);
        }
        self.lines.push(line.to_owned());
    }

    pub fn detail(&self) -> String {
        self.lines
            .iter()
            .map(|line| diagnostic(line))
            .collect::<Vec<_>>()
            .join("\n")
    }

    pub fn read_version(&mut self, client: Client, line: &str) {
        self.missing |= line.eq_ignore_ascii_case("MISSING");
        if self.version.is_some() {
            return;
        }
        let pattern = match client {
            Client::Claude => &CLAUDE,
            Client::Codex => &CODEX,
        };
        self.version = pattern
            .captures(line.trim())
            .map(|found| found[1].to_owned());
    }

    pub fn version(&self) -> Result<String, String> {
        match &self.version {
            Some(version) => Ok(version.clone()),
            None if self.missing => Ok(String::new()),
            None => Err("The client did not report a valid version.".into()),
        }
    }

    pub fn candidate(client: Client, line: &str) -> Option<String> {
        let pattern = match client {
            Client::Claude => &CLAUDE_UPDATE,
            Client::Codex => &CODEX_UPDATE,
        };
        let line = line.trim();
        let hint = if client == Client::Claude {
            line.trim_end_matches('.')
        } else {
            line
        };
        pattern.captures(hint).map(|found| found[1].to_owned())
    }

    pub fn failure(&self, command: &str, code: i32) -> String {
        let mut reason = format!("The {command} command exited with code {code}.");
        if let Some(last) = self.lines.last().filter(|s| !PRIVATE.is_match(s)) {
            reason.push(' ');
            reason.extend(last.trim().chars().take(140));
        }
        reason
    }
}
