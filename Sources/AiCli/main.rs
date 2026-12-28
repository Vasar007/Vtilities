#[cfg(not(any(windows, target_os = "linux")))]
compile_error!("vtilities-ai supports Windows and Linux.");

mod cli;
mod display;
mod operation;
mod output;
mod session;

use serde::Serialize;
use std::{
    io::{self, IsTerminal, Write},
    process::ExitCode,
    sync::{
        atomic::{AtomicBool, AtomicUsize, Ordering},
        mpsc,
    },
    thread,
    time::Duration,
};

static CANCELLED: AtomicBool = AtomicBool::new(false);

fn cancelled() -> bool {
    CANCELLED.load(Ordering::Acquire)
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Kind {
    Local,
    Wsl,
    Ssh,
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Action {
    Version,
    Update,
    Install,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, clap::ValueEnum)]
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

#[derive(Debug)]
struct Request {
    target: String,
    kind: Kind,
    host: String,
    user: String,
    tools: Vec<Client>,
    action: Action,
    timeout: u64,
}

impl Request {
    fn native(&self) -> bool {
        cfg!(windows) && self.kind == Kind::Local
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
enum Status {
    Pending,
    Checking,
    Updating,
    Installing,
    Verifying,
    Retrying,
    OK,
    Updated,
    Installed,
    Unchanged,
    Failed,
    Missing,
    Unverified,
    Cancelled,
    Skipped,
}

impl std::fmt::Display for Status {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{self:?}")
    }
}

#[derive(Debug, Clone, Serialize)]
struct Row {
    target: String,
    tool: Client,
    before: String,
    version: String,
    status: Status,
    message: String,
}

fn confirm(plan: &cli::Plan) -> Result<bool, String> {
    let first = &plan.sites[0];
    if first.action == Action::Version || plan.dry_run || plan.yes {
        return Ok(true);
    }
    if !io::stdin().is_terminal() || !io::stderr().is_terminal() || plan.json {
        return Err("Use --yes to approve changes or --dry-run to preview them.".into());
    }
    let names = plan
        .sites
        .iter()
        .map(|s| s.target.as_str())
        .collect::<Vec<_>>()
        .join(", ");
    let tools = first
        .tools
        .iter()
        .map(|t| t.name())
        .collect::<Vec<_>>()
        .join(", ");
    write!(
        io::stderr(),
        "{:?} {tools} on {names}? [y/N] ",
        first.action
    )
    .map_err(|e| e.to_string())?;
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let mut line = String::new();
        let _ = tx.send(io::stdin().read_line(&mut line).map(|_| line));
    });
    while !cancelled() {
        match rx.recv_timeout(Duration::from_millis(50)) {
            Ok(Ok(line)) => {
                return Ok(matches!(
                    line.trim().to_ascii_lowercase().as_str(),
                    "y" | "yes"
                ));
            }
            Ok(Err(e)) => return Err(e.to_string()),
            Err(mpsc::RecvTimeoutError::Disconnected) => return Err("Input closed.".into()),
            Err(mpsc::RecvTimeoutError::Timeout) => {}
        }
    }
    Ok(false)
}

fn run(plan: cli::Plan) -> u8 {
    let mut display = display::Display::new(plan.json, plan.plain, plan.verbose);
    let diagnostics = display::Diagnostics::new();
    let mut rows = Vec::new();
    let mut tasks = Vec::new();
    for site in &plan.sites {
        tasks.push((site, rows.len()));
        rows.extend(site.tools.iter().map(|&tool| Row {
            target: site.target.clone(),
            tool,
            before: String::new(),
            version: String::new(),
            status: Status::Pending,
            message: String::new(),
        }));
    }
    let mut writing = vec![false; rows.len()];
    let next = AtomicUsize::new(0);
    let (tx, rx) = mpsc::sync_channel(64);
    let mut live = true;
    thread::scope(|scope| {
        for _ in 0..plan.jobs.min(tasks.len()) {
            let tx = tx.clone();
            let tasks = &tasks;
            let next = &next;
            scope.spawn(move || {
                while !cancelled() {
                    let Some(&(site, offset)) = tasks.get(next.fetch_add(1, Ordering::Relaxed))
                    else {
                        break;
                    };
                    // A failed target must not discard the results of other targets.
                    let _ = std::panic::catch_unwind(|| {
                        operation::execute(site, offset, plan.dry_run, &tx)
                    });
                }
            });
        }
        drop(tx);
        for operation::Event { index, row, detail } in rx {
            if matches!(row.status, Status::Updating | Status::Installing) {
                writing[index] = true;
            }
            if plan.verbose && !detail.is_empty() {
                diagnostics.log(format!("{} / {}\n{detail}", row.target, row.tool.name()));
            }
            rows[index] = row;
            if live && display.progress(&rows).is_err() {
                live = false;
            }
        }
    });
    for (row, wrote) in rows.iter_mut().zip(writing) {
        if matches!(
            row.status,
            Status::Pending
                | Status::Checking
                | Status::Updating
                | Status::Installing
                | Status::Verifying
                | Status::Retrying
        ) {
            row.version.clear();
            row.status = if wrote {
                Status::Unverified
            } else if cancelled() {
                Status::Cancelled
            } else {
                Status::Failed
            };
            row.message = if wrote {
                "Write interrupted. Check the version."
            } else if cancelled() {
                "Cancelled."
            } else {
                "Target stopped unexpectedly."
            }
            .to_owned();
        }
    }
    let output = display.finish(&rows);
    if let Err(ref error) = output {
        diagnostics.log(format!("Cannot write results: {error}"));
    }
    if !plan.json {
        for row in rows.iter().filter(|row| !row.message.is_empty()) {
            diagnostics.log(format!(
                "{} / {} - {}",
                row.target,
                row.tool.name(),
                row.message
            ));
        }
    }
    diagnostics.finish();
    if cancelled() {
        130
    } else if rows.iter().any(|r| r.status == Status::Unverified) {
        3
    } else if output.is_err()
        || rows.iter().any(|r| {
            matches!(
                r.status,
                Status::Failed | Status::Missing | Status::Cancelled
            )
        })
    {
        1
    } else {
        0
    }
}

fn install_signals() -> Result<(), String> {
    #[cfg(target_os = "linux")]
    let hup = {
        let mut old = std::mem::MaybeUninit::<libc::sigaction>::uninit();
        // SAFETY: query only, with storage for one action. No worker threads exist yet.
        if unsafe { libc::sigaction(libc::SIGHUP, std::ptr::null(), old.as_mut_ptr()) } != 0 {
            return Err(io::Error::last_os_error().to_string());
        }
        // SAFETY: sigaction initialized old on success.
        unsafe { old.assume_init() }
    };
    ctrlc::set_handler(|| CANCELLED.store(true, Ordering::Release))
        .map_err(|e| format!("Cannot install cancellation handler: {e}"))?;
    #[cfg(target_os = "linux")]
    if hup.sa_sigaction == libc::SIG_IGN {
        // SAFETY: restore the inherited ignore disposition of a nohup invocation.
        if unsafe { libc::sigaction(libc::SIGHUP, &hup, std::ptr::null_mut()) } != 0 {
            return Err(io::Error::last_os_error().to_string());
        }
    }
    Ok(())
}

fn start() -> Result<u8, String> {
    let plan = cli::parse()?;
    #[cfg(windows)]
    session::isolate_stdio().map_err(|e| format!("Cannot isolate standard handles: {e}"))?;
    install_signals()?;
    if !confirm(&plan)? {
        return Ok(130);
    }
    Ok(run(plan))
}

fn main() -> ExitCode {
    match start() {
        Ok(code) => ExitCode::from(code),
        Err(error) => {
            let _ = writeln!(io::stderr(), "vtilities-ai: {error}");
            ExitCode::from(2)
        }
    }
}
