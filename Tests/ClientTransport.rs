use std::env;
use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::time::Duration;

fn wait_for(path: &std::path::Path) {
    let deadline = std::time::Instant::now() + Duration::from_secs(30);
    while !path.exists() {
        assert!(std::time::Instant::now() < deadline, "Fixture timed out");
        std::thread::sleep(Duration::from_millis(20));
    }
}

#[cfg(windows)]
fn detach_pipes() -> io::Result<()> {
    use std::os::windows::io::{AsRawHandle, RawHandle};
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn SetHandleInformation(handle: RawHandle, mask: u32, flags: u32) -> i32;
    }

    // Redirecting the helper's stdio alone leaves inherited copies of the pipes open.
    const HANDLE_FLAG_INHERIT: u32 = 1;
    for pipe in [io::stdout().as_raw_handle(), io::stderr().as_raw_handle()] {
        // SAFETY: the single-threaded fixture owns both live standard handles.
        if unsafe { SetHandleInformation(pipe, HANDLE_FLAG_INHERIT, 0) } == 0 {
            return Err(io::Error::last_os_error());
        }
    }
    Ok(())
}

#[cfg(windows)]
fn native(exe: &std::path::Path, command: &str) -> io::Result<()> {
    use std::os::windows::process::CommandExt;
    use std::process::{Command, Stdio};

    let name = exe.file_stem().unwrap().to_str().unwrap();
    let root = std::path::PathBuf::from(env::var_os("USERPROFILE").unwrap()).join(".local/bin");
    let file = |suffix: &str| root.join(format!("{name}.{suffix}"));
    let state = file("state");
    assert_eq!(env::var("CODEX_NON_INTERACTIVE").unwrap(), "1");
    match command {
        "helper" => wait_for(&file("release")),
        "--version" => {
            writeln!(
                OpenOptions::new()
                    .create(true)
                    .append(true)
                    .open(file("reads"))?,
                "version"
            )?;
            if file("slow").exists() {
                std::thread::sleep(Duration::from_secs(30));
            }
            if file("disappear").exists() || file("broken").exists() {
                fs::rename(exe, exe.with_extension("offline"))?;
                if file("broken").exists() {
                    fs::write(exe, "Invalid executable")?;
                }
            }
            let version = if state.exists() {
                fs::read_to_string(state)?
            } else {
                "1.0.0".to_owned()
            };
            if file("progress").exists() {
                print!("Checking...\rcodex-cli 1.2.3-beta.1+build\r");
            } else if name == "codex" {
                println!("codex-cli {}", version.trim());
            } else {
                println!("{} (Claude Code)", version.trim());
            }
        }
        "update" => {
            assert_eq!(env::var("OS").unwrap(), "Windows_NT");
            writeln!(
                OpenOptions::new()
                    .create(true)
                    .append(true)
                    .open(file("calls"))?,
                "update"
            )?;
            if file("hold").exists() {
                wait_for(&file("release"));
            }
            if file("verbose").exists() {
                for _ in 0..32 {
                    println!("{}", "x".repeat(1024));
                }
            }
            if file("background").exists() {
                const CREATE_NO_WINDOW: u32 = 0x0800_0000;
                detach_pipes()?;
                let helper = Command::new(exe)
                    .arg("helper")
                    .creation_flags(CREATE_NO_WINDOW)
                    .stdin(Stdio::null())
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .spawn()?;
                fs::write(file("pid"), helper.id().to_string())?;
            }
            if file("fail").exists() {
                eprintln!("\x1b[31mDownload\x7f\u{84} failed.\x1b[0m");
                std::process::exit(7);
            }
            println!("Connecting to 10.0.0.1");
            if file("beta").exists() {
                println!("Updating to 1.0.1-beta.1...");
                fs::write(state, "1.0.1-beta.1")?;
            } else {
                if name == "codex" {
                    eprintln!("==> Resolved version: 1.0.1");
                } else {
                    println!("Updating from 1.0.0 to 1.0.1");
                }
                fs::write(state, "1.0.1")?;
            }
        }
        _ => panic!("Unexpected client argument {command}"),
    }
    Ok(())
}

fn main() -> io::Result<()> {
    let exe = env::current_exe()?;
    let args: Vec<_> = env::args().skip(1).collect();
    #[cfg(windows)]
    if exe.ends_with("codex.exe") || exe.ends_with("claude.exe") {
        assert_eq!(args.len(), 1);
        return native(&exe, &args[0]);
    }
    let wsl = exe.ends_with("wsl.exe");
    if wsl {
        assert_eq!(&args[..5], ["--cd", "~", "-e", "bash", "-c"]);
        assert_eq!(&args[6..], ["ai", "tester", "", "wsl"]);
    } else {
        assert!(args.contains(&"BatchMode=yes".into()));
        assert!(args.contains(&"StrictHostKeyChecking=yes".into()));
        assert_eq!(args[args.len() - 2], "fixture.invalid");
        assert!(args.last().unwrap().ends_with("' ai agent"));
    }
    let dir = exe.parent().unwrap();
    let mut log = OpenOptions::new()
        .create(true)
        .append(true)
        .open(dir.join("requests"))?;
    writeln!(log, "connect")?;
    let mode = fs::read_to_string(dir.join("mode"))?;
    let shared = if wsl { dir } else { dir.parent().unwrap() };
    if mode == "parallel" {
        fs::write(shared.join(if wsl { "wsl-ready" } else { "ssh-ready" }), "")?;
        let peer = shared.join(if wsl { "ssh-ready" } else { "wsl-ready" });
        wait_for(&peer);
    } else if mode == "sequential" {
        if wsl {
            assert!(shared.join("ssh-done").exists(), "Overlapping jobs");
        } else {
            std::thread::sleep(Duration::from_millis(400));
        }
    }
    let changed = dir.join("changed");
    for line in io::stdin().lines() {
        let request = line?;
        writeln!(log, "{request}")?;
        match request.as_str() {
            "codex version" if mode == "transport-missing" => {
                eprintln!("MISSING");
                std::thread::sleep(Duration::from_millis(100));
                println!("L:invalid version");
            }
            "codex version" if mode == "noisy" => {
                let version = if changed.exists() { "1.1.0" } else { "1.0.0" };
                println!("L:codex-cli {version}");
                for _ in 0..35 {
                    println!("L:Warning message");
                }
            }
            "codex version" if mode == "long-error" => {
                eprintln!("{} Permission denied", "x".repeat(4096));
                return Ok(());
            }
            "codex version" if mode == "oversize" => {
                print!("L:codex-cli 1.0.0{}", " ".repeat(128 * 1024));
                return Ok(());
            }
            "codex version" if mode == "prerelease" && changed.exists() => {
                println!("L:{}codex-cli 1.2.0-beta.1", " ".repeat(1009));
            }
            "codex version" if mode == "denied" => {
                eprintln!("Permission denied");
                return Ok(());
            }
            "codex version" if mode == "retry" && !dir.join("retried").exists() => {
                fs::write(dir.join("retried"), "")?;
                return Ok(());
            }
            "codex version" if changed.exists() => println!("L:codex-cli 1.1.0"),
            "codex version" if mode == "install" => println!("L:MISSING"),
            "codex version" if mode == "bad" => println!("L:server 10.1.2.3"),
            "codex version" => println!("L:codex-cli 1.0.0"),
            "claude version" => println!("L:2.0.0 (Claude Code)"),
            "codex update" | "codex install" => {
                if mode == "slow-hint" {
                    println!("L:Resolved version: 1.2.0");
                }
                if mode == "slow" || mode == "slow-hint" {
                    std::thread::sleep(Duration::from_secs(30));
                }
                fs::write(&changed, "")?;
                if mode == "oversize-write" {
                    print!("L:{}", "x".repeat(128 * 1024));
                    return Ok(());
                }
                if mode == "mismatch" || mode == "prerelease" {
                    println!("L:{}Resolved version: 1.2.0", " ".repeat(1010));
                }
                if mode == "drop" || mode == "install" {
                    return Ok(());
                }
            }
            _ => panic!("Unexpected request {request}"),
        }
        println!("E:0");
    }
    if mode == "sequential" && !wsl {
        fs::write(shared.join("ssh-done"), "")?;
    }
    Ok(())
}
