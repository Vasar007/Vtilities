use crate::{Result, event};
use serde_json::json;
use std::collections::VecDeque;
use std::io::{self, BufRead, BufReader};
use std::path::Path;
use std::process::{Command, ExitStatus, Stdio};
use std::thread;

pub struct Job<'a> {
    program: &'a str,
    encoder: &'a str,
    options: Vec<String>,
}

impl<'a> Job<'a> {
    pub fn new(program: &'a str, encoder: &'a str, mode: &str, value: &str) -> Result<Self> {
        let options = match mode {
            "compress" | "mix" => {
                let mut options = vec!["-map", "0:v:0", "-c:v", encoder, "-b:v", value];
                if mode == "mix" {
                    options.extend([
                        "-filter_complex",
                        "[0:a:0][0:a:1]amix=inputs=2:duration=longest[mix]",
                        "-map",
                        "[mix]",
                        "-c:a",
                        "aac",
                    ]);
                } else {
                    options.extend(["-map", "0:a?", "-c:a", "copy"]);
                }
                options.into_iter().map(String::from).collect()
            }
            "resize" => resize(encoder, value)?,
            _ => return Err("Unknown video operation.".into()),
        };
        Ok(Self {
            program,
            encoder,
            options,
        })
    }

    fn command(&self) -> Result<Command> {
        if self.program.is_empty() {
            return Err("Cannot find ffmpeg on PATH.".into());
        }
        let mut command = Command::new(self.program);
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x08000000;
            command.creation_flags(CREATE_NO_WINDOW);
        }
        command.stdin(Stdio::null());
        Ok(command)
    }

    pub fn check(&self) -> Result<()> {
        event(json!({"event":"probe"}))?;
        let output = self
            .command()?
            .args(["-hide_banner", "-encoders"])
            .output()?;
        check_status(output.status, &String::from_utf8_lossy(&output.stderr))?;
        for line in String::from_utf8_lossy(&output.stdout).lines() {
            let mut fields = line.split_whitespace();
            if fields.next().is_some_and(|s| s.starts_with('V'))
                && fields.next() == Some(self.encoder)
            {
                return Ok(());
            }
        }
        Err(format!("FFmpeg does not list {}. Install an FFmpeg build with this encoder or choose another encoder.", self.encoder).into())
    }

    pub fn encode(&self, input: &Path, temp: &Path) -> Result<()> {
        let mut child = self
            .command()?
            .args([
                "-nostdin",
                "-n",
                "-loglevel",
                "error",
                "-xerror",
                "-nostats",
                "-progress",
                "pipe:1",
                "-i",
            ])
            .arg(input)
            .args(&self.options)
            .arg(temp)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()?;
        let stderr = child.stderr.take().unwrap();
        let errors = thread::spawn(move || error_tail(BufReader::new(stderr)));
        let progress = report_progress(BufReader::new(child.stdout.take().unwrap()));
        if progress.is_err() {
            let _ = child.kill();
        }
        let status = child.wait()?;
        let details = errors.join().map_err(|_| "Cannot read FFmpeg errors.")??;
        progress?;
        check_status(status, &details)
    }
}

fn resize(encoder: &str, size: &str) -> Result<Vec<String>> {
    let even = |s: &str| {
        (1..=5).contains(&s.len())
            && !s.starts_with('0')
            && s.bytes().all(|c| c.is_ascii_digit())
            && s.parse::<u32>().is_ok_and(|n| n % 2 == 0)
    };
    if !size
        .split_once(':')
        .is_some_and(|(w, h)| even(w) && even(h))
    {
        return Err("Specify an even width and height, for example 1920:1080.".into());
    }
    let scale = format!("scale={size}:flags=lanczos,setsar=1");
    let format = if encoder == "hevc_nvenc" {
        "p010le"
    } else {
        "yuv420p"
    };
    let mut args = vec![
        "-map", "0:v:0", "-map", "0:a?", "-vf", &scale, "-c:v", encoder, "-c:a", "copy",
        "-pix_fmt", format,
    ];
    match encoder {
        "hevc_nvenc" | "h264_nvenc" => args.extend(["-rc", "vbr", "-cq", "16", "-b:v", "0"]),
        "libx264" | "libx265" => {
            args.extend(["-crf", "16", "-preset", "veryslow", "-tune"]);
            if encoder == "libx264" {
                args.extend([
                    "film",
                    "-x264-params",
                    "ref=5:bframes=8:me=umh:subme=9:trellis=2:rc-lookahead=60",
                ]);
            } else {
                args.extend(["grain", "-x265-params",
                    "aq-mode=3:aq-strength=1.2:psy-rd=2:psy-rdoq=1.5:rd=6:bframes=8:ref=6:ctu=32:subme=4:merange=64:rc-lookahead=60"]);
            }
        }
        _ => return Err("Unknown video encoder.".into()),
    }
    Ok(args.into_iter().map(String::from).collect())
}

fn report_progress(reader: impl BufRead) -> io::Result<()> {
    for line in reader.lines() {
        let line = line?;
        if let Some(time) = line.strip_prefix("out_time=") {
            let time = time.split('.').next().unwrap();
            if time.as_bytes().first().is_some_and(u8::is_ascii_digit) {
                event(json!({"event":"progress", "time":time}))?;
                // The host can cancel even on the last progress update.
                let mut reply = String::new();
                io::stdin().read_line(&mut reply)?;
                if reply.trim_end() != "continue" {
                    return Err(io::Error::other("PowerShell stopped the conversion."));
                }
            }
        }
    }
    Ok(())
}

fn error_tail(reader: impl BufRead) -> io::Result<String> {
    let mut tail = VecDeque::new();
    for line in reader.split(b'\n') {
        if tail.len() == 8 {
            tail.pop_front();
        }
        tail.push_back(
            String::from_utf8_lossy(&line?)
                .trim_end()
                .chars()
                .take(1024)
                .collect::<String>(),
        );
    }
    Ok(tail.into_iter().collect::<Vec<_>>().join("\n"))
}

fn check_status(status: ExitStatus, details: &str) -> Result<()> {
    if !status.success() {
        return Err(format!(
            "ffmpeg failed (exit {}). {}",
            status.code().unwrap_or(-1),
            details.trim()
        )
        .into());
    }
    Ok(())
}
