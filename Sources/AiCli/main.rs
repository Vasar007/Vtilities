mod output;
mod session;

use std::{io, path::PathBuf, thread, time::Duration};

use serde::Deserialize;
use serde_json::json;

use output::Output;
use session::Session;

#[derive(Clone, Copy, Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
enum Kind {
    Local,
    Wsl,
    Ssh,
}

#[derive(Clone, Copy, Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
enum Action {
    Version,
    Update,
    Install,
}

#[derive(Clone, Copy, Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
enum Client {
    Claude,
    Codex,
}

impl Client {
    fn name(self) -> &'static str {
        match self {
            Self::Claude => "claude",
            Self::Codex => "codex",
        }
    }
}

#[derive(Deserialize)]
struct Request {
    target: String,
    kind: Kind,
    host: String,
    user: String,
    bin: PathBuf,
    pwsh: PathBuf,
    tools: Vec<Client>,
    action: Action,
    install: bool,
    timeout: u64,
}

impl Request {
    fn native(&self) -> bool {
        cfg!(windows) && self.kind == Kind::Local
    }
}

enum RequestError {
    Launch(io::Error),
    Interrupted(io::Error),
}

struct Operation<'a> {
    site: &'a Request,
    client: Client,
    before: String,
    candidate: String,
    output: Output,
    session: &'a mut Option<Session>,
}

impl Operation<'_> {
    fn event(&self, status: &str, version: &str, message: &str, detail: &str) {
        println!(
            "{}",
            json!({
                "Target": self.site.target, "Tool": self.client.name(), "Before": self.before,
                "Version": version, "Status": status, "Message": message, "Detail": detail
            })
        );
    }

    fn request(&mut self, command: &str, stage: &str) -> Result<i32, RequestError> {
        self.output.clear();
        let mut session = match self.session.take() {
            Some(session) => session,
            None => match Session::start(self.site, self.client, command)
                .map_err(RequestError::Launch)?
            {
                Some(session) => session,
                None if command != "version" => {
                    return Err(RequestError::Launch(io::Error::new(
                        io::ErrorKind::NotFound,
                        "The client is missing.",
                    )));
                }
                None => {
                    self.output.push("MISSING");
                    self.output.read_version(self.client, "MISSING");
                    return Ok(0);
                }
            },
        };
        let code = session
            .execute(self.site, self.client, command, |line| {
                self.output.push(line);
                if command == "version" {
                    self.output.read_version(self.client, line);
                } else if let Some(version) = Output::candidate(self.client, line)
                    && self.candidate != version
                {
                    self.candidate = version;
                    self.event(stage, &self.candidate, "", "");
                }
            })
            .map_err(RequestError::Interrupted)?;
        if !self.site.native() {
            *self.session = Some(session);
        }
        Ok(code)
    }

    fn version(&mut self) -> Result<String, String> {
        let mut retries = 0;
        loop {
            match self.request("version", "Checking") {
                Ok(0) => return self.output.version(),
                Ok(code) => return Err(self.output.failure("version", code)),
                Err(RequestError::Launch(error)) => return Err(error.to_string()),
                Err(RequestError::Interrupted(error)) => {
                    let reason = error.to_string();
                    let lower = reason.to_lowercase();
                    let reason = output::diagnostic(&reason);
                    if self.site.kind != Kind::Ssh
                        || error.kind() == io::ErrorKind::InvalidData
                        || retries == 2
                        || [
                            "permission denied",
                            "host key",
                            "wrong user",
                            "bad configuration",
                        ]
                        .iter()
                        .any(|s| lower.contains(s))
                    {
                        return Err(reason);
                    }
                    self.event("Retrying", &self.candidate, &reason, "");
                    thread::sleep(Duration::from_secs(1 << retries));
                    retries += 1;
                }
            }
        }
    }

    fn verify(
        &mut self,
        interruption: Option<io::Error>,
    ) -> Result<(&'static str, String), String> {
        let version = self.version()?;
        if let Some(error) = &interruption
            && error.kind() == io::ErrorKind::InvalidData
        {
            return Err(error.to_string());
        }
        if version.is_empty() {
            return Err("The client is missing after the update.".into());
        }
        if !self.candidate.is_empty() && !version.eq_ignore_ascii_case(&self.candidate) {
            return Err(format!("Expected {}. Found {version}.", self.candidate));
        }
        let status = if self.before.is_empty() {
            "Installed"
        } else if !self.before.eq_ignore_ascii_case(&version) {
            "Updated"
        } else if interruption.is_some() {
            return Err("The connection closed before the update result arrived.".into());
        } else {
            "Unchanged"
        };
        Ok((status, version))
    }

    fn run(&mut self) {
        self.event("Checking", "", "", "");
        self.before = match self.version() {
            Ok(version) => version,
            Err(reason) => return self.event("Failed", "", &reason, &self.output.detail()),
        };
        let (command, stage) = if self.before.is_empty() {
            if self.site.native()
                || self.client != Client::Codex
                || self.site.action == Action::Version
                || !(self.site.install || self.site.action == Action::Install)
            {
                return self.event("Missing", "", "The client is missing.", "");
            }
            ("install", "Installing")
        } else if self.site.action == Action::Update {
            ("update", "Updating")
        } else {
            return self.event("OK", &self.before, "", "");
        };

        self.event(stage, "", "", "");
        // The installer can outlive a broken connection. Only version reads can retry.
        let interruption = match self.request(command, stage) {
            Ok(0) => None,
            Ok(code) => {
                return self.event(
                    "Failed",
                    "",
                    &self.output.failure(command, code),
                    &self.output.detail(),
                );
            }
            Err(RequestError::Launch(error)) => {
                return self.event("Failed", "", &error.to_string(), "");
            }
            Err(RequestError::Interrupted(error)) => {
                self.event(
                    "Retrying",
                    &self.candidate,
                    &output::diagnostic(&error.to_string()),
                    "",
                );
                Some(error)
            }
        };
        let detail = self.output.detail();
        self.event("Verifying", &self.candidate, "", "");
        match self.verify(interruption) {
            Ok((status, version)) => self.event(status, &version, "", &detail),
            Err(reason) => self.event(
                "Unverified",
                "",
                &reason,
                &format!("{detail}\n{}", self.output.detail()),
            ),
        }
    }
}

fn main() -> io::Result<()> {
    let site: Request = serde_json::from_reader(io::stdin().lock())?;
    if !(1..=86400).contains(&site.timeout) || site.tools.is_empty() {
        return Err(io::Error::other("Invalid worker request."));
    }
    let mut session = None;
    for client in [Client::Claude, Client::Codex] {
        if site.tools.contains(&client) {
            Operation {
                site: &site,
                client,
                before: String::new(),
                candidate: String::new(),
                output: Output::default(),
                session: &mut session,
            }
            .run();
        }
    }
    Ok(())
}
