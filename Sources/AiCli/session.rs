use crate::{Client, Kind, Request, output::clean};
use process_wrap::std::{ChildWrapper, CommandWrap};
use regex::Regex;
use std::{
    env,
    io::{self, BufRead, BufReader, Read, Write},
    path::PathBuf,
    process::{Command, Stdio},
    sync::mpsc::{self, Receiver, RecvTimeoutError, SyncSender},
    thread,
    time::{Duration, Instant},
};

fn directory(key: &str) -> io::Result<PathBuf> {
    env::var_os(key)
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
        .ok_or_else(|| io::Error::other(format!("Missing {key} directory.")))
}

fn native(site: &Request, client: Client, op: &str) -> io::Result<Option<Command>> {
    let custom = !site.bin.as_os_str().is_empty();
    let dir = if custom {
        site.bin.clone()
    } else {
        match client {
            Client::Claude => directory("USERPROFILE")?.join(".local/bin"),
            Client::Codex => directory("LOCALAPPDATA")?.join("Programs/OpenAI/Codex/bin"),
        }
    };
    let exe = dir.join(format!("{}.exe", client.name()));
    let mut command = if exe.is_file() {
        Command::new(exe)
    } else if custom && exe.with_extension("ps1").is_file() {
        let mut shell = Command::new(&site.pwsh);
        shell
            .args(["-NoProfile", "-File"])
            .arg(exe.with_extension("ps1"));
        shell
    } else {
        return Ok(None);
    };
    command.arg(if op == "version" {
        "--version"
    } else {
        "update"
    });
    if env::var_os("OS").is_none_or(|s| s.is_empty()) {
        command.env("OS", "Windows_NT");
    }
    Ok(Some(command))
}

fn shell(site: &Request) -> io::Result<Command> {
    let script = format!(
        "MAX_LINE_BYTES={MAX_LINE_BYTES}\n{}",
        include_str!("ClientSession.sh").replace('\r', "")
    );
    let user = if site.user.is_empty() {
        if site.kind == Kind::Ssh { "agent" } else { "-" }
    } else if Regex::new(r"^[a-z_][a-z0-9_-]*$")
        .unwrap()
        .is_match(&site.user)
    {
        &site.user
    } else {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "Invalid user name.",
        ));
    };
    match site.kind {
        Kind::Ssh => {
            if !Regex::new(r"^[a-zA-Z0-9_][a-zA-Z0-9._-]*$")
                .unwrap()
                .is_match(&site.host)
            {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidInput,
                    "Invalid SSH alias.",
                ));
            }
            let mut ssh = if cfg!(windows) {
                Command::new(directory("SystemRoot")?.join("System32/OpenSSH/ssh.exe"))
            } else {
                Command::new("ssh")
            };
            let quoted = script.replace('\'', "'\"'\"'");
            ssh.args([
                "-T",
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                "ConnectTimeout=15",
                "-o",
                "ServerAliveInterval=15",
                "-o",
                "ServerAliveCountMax=3",
                &site.host,
            ])
            .arg(format!("bash -c '{quoted}' ai {user}"));
            Ok(ssh)
        }
        Kind::Wsl => {
            let mut wsl = Command::new(directory("SystemRoot")?.join("System32/wsl.exe"));
            wsl.args([
                "--cd", "~", "-e", "bash", "-c", &script, "ai", user, "", "wsl",
            ]);
            Ok(wsl)
        }
        Kind::Local => {
            let mut bash = Command::new("bash");
            bash.args(["-c", &script, "ai", user]).arg(&site.bin);
            Ok(bash)
        }
    }
}

type Line = io::Result<(bool, String)>;
const MAX_LINE_BYTES: usize = 64 * 1024;

fn read_pipe(pipe: impl Read + Send + 'static, stderr: bool, tx: SyncSender<Line>, framed: bool) {
    let limit = if framed {
        MAX_LINE_BYTES + b"L:".len()
    } else {
        MAX_LINE_BYTES
    };
    thread::spawn(move || {
        let mut reader = BufReader::new(pipe);
        let mut line = Vec::new();
        loop {
            let bytes = match reader.fill_buf() {
                Ok(bytes) => bytes,
                Err(error) => {
                    let _ = tx.send(Err(error));
                    return;
                }
            };
            // Native progress can end in CR alone.
            let end = bytes.iter().position(|b| matches!(b, b'\r' | b'\n'));
            let count = end.unwrap_or(bytes.len());
            if line.len() + count > limit {
                let _ = tx.send(Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    "The client output line is too long.",
                )));
                return;
            }
            line.extend_from_slice(&bytes[..count]);
            if (end.is_some() || bytes.is_empty()) && !line.is_empty() {
                let text = String::from_utf8_lossy(&line).into_owned();
                if tx.send(Ok((stderr, text))).is_err() {
                    return;
                }
                line.clear();
            }
            if bytes.is_empty() {
                return;
            }
            reader.consume(count + usize::from(end.is_some()));
        }
    });
}

pub struct Session {
    child: Box<dyn ChildWrapper>,
    lines: Receiver<Line>,
    native_exited: bool,
}

impl Session {
    pub fn start(site: &Request, client: Client, op: &str) -> io::Result<Option<Self>> {
        let mut command = if site.native() {
            let Some(cmd) = native(site, client, op)? else {
                return Ok(None);
            };
            cmd
        } else {
            shell(site)?
        };
        command
            .stdin(if site.native() {
                Stdio::null()
            } else {
                Stdio::piped()
            })
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .env("CODEX_NON_INTERACTIVE", "1");
        let mut group = CommandWrap::from(command);
        #[cfg(unix)]
        group.wrap(process_wrap::std::ProcessGroup::leader());
        #[cfg(windows)]
        {
            use process_wrap::std::{CreationFlags, JobObject, KillOnDrop};
            use windows::Win32::System::Threading::CREATE_NO_WINDOW;
            group
                .wrap(CreationFlags(CREATE_NO_WINDOW.0))
                .wrap(JobObject);
            if !site.native() {
                group.wrap(KillOnDrop);
            }
        }
        let mut child = group.spawn()?;
        let (tx, lines) = mpsc::sync_channel(64);
        read_pipe(
            child.stdout().take().unwrap(),
            false,
            tx.clone(),
            !site.native(),
        );
        read_pipe(child.stderr().take().unwrap(), true, tx, false);
        Ok(Some(Self {
            child,
            lines,
            native_exited: false,
        }))
    }

    pub fn execute(
        &mut self,
        site: &Request,
        client: Client,
        op: &str,
        mut emit: impl FnMut(&str),
    ) -> io::Result<i32> {
        let deadline = Instant::now() + Duration::from_secs(site.timeout);
        let timeout = || {
            io::Error::new(
                io::ErrorKind::TimedOut,
                format!("The {op} command timed out."),
            )
        };
        if let Some(input) = self.child.stdin() {
            writeln!(input, "{} {op}", client.name())?;
            input.flush()?;
        }
        let mut reason = "The connection closed.".to_owned();
        loop {
            let left = deadline
                .checked_duration_since(Instant::now())
                .ok_or_else(timeout)?;
            let (stderr, line) = match self.lines.recv_timeout(left) {
                Ok(item) => item?,
                Err(RecvTimeoutError::Timeout) => return Err(timeout()),
                Err(RecvTimeoutError::Disconnected) => break,
            };
            let mut data = line.as_str();
            if !site.native() && !stderr {
                if let Some(code) = data.strip_prefix("E:").and_then(|s| s.parse::<u8>().ok()) {
                    return Ok(i32::from(code));
                }
                let Some(payload) = data.strip_prefix("L:") else {
                    continue;
                };
                data = payload;
            }
            let data = clean(data);
            if !data.trim().is_empty() {
                if !site.native() && stderr {
                    reason.clone_from(&data);
                    // Bash sends both client streams in L: records. SSH and WSL own stderr.
                    continue;
                }
                emit(&data);
            }
        }
        if !site.native() {
            return Err(io::Error::other(reason));
        }
        loop {
            // Both pipes are closed. A detached helper can outlive the native client.
            if let Some(exit) = self.child.inner_mut().try_wait()? {
                self.native_exited = true;
                return Ok(exit.code().unwrap_or(-1));
            }
            if Instant::now() >= deadline {
                return Err(timeout());
            }
            thread::sleep(Duration::from_millis(10));
        }
    }
}

impl Drop for Session {
    fn drop(&mut self) {
        if self.native_exited {
            return;
        }
        self.child.stdin().take();
        let limit = Instant::now() + Duration::from_millis(500);
        while Instant::now() < limit {
            if matches!(self.child.try_wait(), Ok(Some(_))) {
                return;
            }
            thread::sleep(Duration::from_millis(10));
        }
        let _ = self.child.kill();
    }
}
