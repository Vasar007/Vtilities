use crate::{
    Action, Client, Kind, Request, Row, Status, cancelled,
    output::{self, Output},
    session::{self, Session},
};
use std::{io, sync::mpsc::SyncSender, thread, time::Duration};

pub struct Event {
    pub index: usize,
    pub row: Row,
    pub detail: String,
}

pub fn execute(site: &Request, offset: usize, preview: bool, events: &SyncSender<Event>) {
    let lock = if site.native() && !preview && site.action == Action::Update {
        Some(session::lock_native())
    } else {
        None
    };
    let mut session = None;
    for (pos, &client) in site.tools.iter().enumerate() {
        if cancelled() {
            break;
        }
        let mut operation = Operation {
            site,
            client,
            before: String::new(),
            candidate: String::new(),
            output: Output::default(),
            session: &mut session,
            index: offset + pos,
            events,
            preview,
        };
        if let Some(Err(error)) = &lock {
            operation.event(Status::Failed, "", &error.to_string(), "");
        } else {
            operation.run();
        }
    }
}

enum RequestError {
    Launch(io::Error),
    Interrupted(io::Error),
}

struct Operation<'a> {
    index: usize,
    events: &'a SyncSender<Event>,
    preview: bool,
    site: &'a Request,
    client: Client,
    before: String,
    candidate: String,
    output: Output,
    session: &'a mut Option<Session>,
}

impl Operation<'_> {
    fn event(&self, status: Status, version: &str, message: &str, detail: &str) {
        let row = Row {
            target: self.site.target.clone(),
            tool: self.client,
            before: self.before.clone(),
            version: version.to_owned(),
            status,
            message: message.to_owned(),
        };
        let _ = self.events.send(Event {
            index: self.index,
            row,
            detail: detail.to_owned(),
        });
    }

    fn request(&mut self, command: &str, stage: Status) -> Result<i32, RequestError> {
        self.output.clear();
        if cancelled() {
            return Err(RequestError::Launch(io::Error::new(
                io::ErrorKind::Interrupted,
                "Cancelled.",
            )));
        }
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
            match self.request("version", Status::Checking) {
                Ok(0) => return self.output.version(),
                Ok(code) => return Err(self.output.failure("version", code)),
                Err(RequestError::Launch(error)) => return Err(error.to_string()),
                Err(RequestError::Interrupted(error)) => {
                    let reason = error.to_string();
                    let lower = reason.to_lowercase();
                    let reason = output::diagnostic(&reason);
                    if cancelled()
                        || self.site.kind != Kind::Ssh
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
                    self.event(Status::Retrying, &self.candidate, &reason, "");
                    for _ in 0..(20 << retries) {
                        if cancelled() {
                            return Err("Cancelled.".into());
                        }
                        thread::sleep(Duration::from_millis(50));
                    }
                    retries += 1;
                }
            }
        }
    }

    fn verify(&mut self, interruption: Option<&io::Error>) -> Result<(Status, String), String> {
        let version = self.version()?;
        if let Some(error) = interruption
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
            Status::Installed
        } else if !self.before.eq_ignore_ascii_case(&version) {
            Status::Updated
        } else if let Some(error) = interruption {
            return Err(output::diagnostic(&error.to_string()));
        } else {
            Status::Unchanged
        };
        Ok((status, version))
    }

    fn run(&mut self) {
        self.event(Status::Checking, "", "", "");
        self.before = match self.version() {
            Ok(version) => version,
            Err(_) if cancelled() => return self.event(Status::Cancelled, "", "Cancelled.", ""),
            Err(reason) => return self.event(Status::Failed, "", &reason, &self.output.detail()),
        };
        let (command, stage) = if self.before.is_empty() {
            if self.site.native()
                || self.client != Client::Codex
                || self.site.action != Action::Install
            {
                return self.event(Status::Missing, "", "The client is missing.", "");
            }
            ("install", Status::Installing)
        } else if self.site.action == Action::Update {
            ("update", Status::Updating)
        } else {
            return self.event(Status::OK, &self.before, "", "");
        };

        if self.preview {
            return self.event(Status::Skipped, &self.before, "", "");
        }
        if cancelled() {
            return self.event(Status::Cancelled, "", "Cancelled.", "");
        }
        self.event(stage, "", "", "");
        // The installer can outlive a broken connection. Only version reads can retry.
        let interruption = match self.request(command, stage) {
            Ok(0) => None,
            Ok(code) => {
                return self.event(
                    Status::Failed,
                    "",
                    &self.output.failure(command, code),
                    &self.output.detail(),
                );
            }
            Err(RequestError::Launch(_)) if cancelled() => {
                return self.event(Status::Cancelled, "", "Cancelled.", "");
            }
            Err(RequestError::Launch(error)) => {
                return self.event(Status::Failed, "", &error.to_string(), "");
            }
            Err(RequestError::Interrupted(_)) if cancelled() => {
                return self.event(
                    Status::Unverified,
                    "",
                    "Interrupted during a write. Check the version.",
                    "",
                );
            }
            Err(RequestError::Interrupted(error)) => {
                self.event(
                    Status::Retrying,
                    &self.candidate,
                    &output::diagnostic(&error.to_string()),
                    "",
                );
                Some(error)
            }
        };
        let detail = self.output.detail();
        self.event(Status::Verifying, &self.candidate, "", "");
        match self.verify(interruption.as_ref()) {
            Ok((status, version)) => self.event(status, &version, "", &detail),
            Err(mut reason) => {
                if let Some(error) = interruption {
                    let cause = output::diagnostic(&error.to_string());
                    if reason != cause {
                        reason = format!("{cause} {reason}");
                    }
                }
                self.event(
                    Status::Unverified,
                    "",
                    &reason,
                    &format!("{detail}\n{}", self.output.detail()),
                );
            }
        }
    }
}
