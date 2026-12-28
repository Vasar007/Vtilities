use std::env;
use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::time::Duration;

fn main() -> io::Result<()> {
    let exe = env::current_exe()?;
    let args: Vec<_> = env::args().skip(1).collect();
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
        let deadline = std::time::Instant::now() + Duration::from_secs(5);
        while !peer.exists() {
            assert!(std::time::Instant::now() < deadline, "No overlap");
            std::thread::sleep(Duration::from_millis(10));
        }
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
                if mode == "slow" {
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
