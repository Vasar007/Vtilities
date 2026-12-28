mod ffmpeg;
mod output;

use serde_json::{Value, json};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::{env, fs, process::ExitCode};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

fn event(value: Value) -> io::Result<()> {
    let mut out = io::stdout().lock();
    writeln!(out, "{value}")?;
    out.flush()
}

fn visible(file: &fs::DirEntry) -> io::Result<bool> {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        const HIDDEN: u32 = 2;
        Ok(file.metadata()?.file_attributes() & HIDDEN == 0)
    }
    #[cfg(not(windows))]
    {
        Ok(!file.file_name().as_encoded_bytes().starts_with(b"."))
    }
}

fn videos(folder: &Path, extensions: &[String]) -> Result<Vec<PathBuf>> {
    let mut files = Vec::new();
    for entry in fs::read_dir(folder)? {
        let entry = entry?;
        let path = entry.path();
        if path
            .extension()
            .is_some_and(|ext| extensions.iter().any(|e| ext.eq_ignore_ascii_case(e)))
            && visible(&entry)?
            && path.is_file()
        {
            if path.to_str().is_none() {
                return Err("File name is not valid Unicode.".into());
            }
            files.push(path);
        }
    }
    files.sort_by_cached_key(|path| path.to_string_lossy().to_lowercase());
    Ok(files)
}

fn approved(input: &Path, output: &Path, action: &str) -> Result<bool> {
    event(json!({"event":"confirm", "input":input, "output":output, "action":action}))?;
    let mut answer = String::new();
    io::stdin().read_line(&mut answer)?;
    match answer.trim_end() {
        "yes" => Ok(true),
        "no" => Ok(false),
        _ => Err("Missing confirmation from PowerShell.".into()),
    }
}

fn run() -> Result<()> {
    let args: Vec<_> = env::args().skip(1).collect();
    let [program, encoder, mode, source, target, value, extra @ ..] = args.as_slice() else {
        return Err("Run Compress-Video or Convert-VideoFolder from PowerShell.".into());
    };
    let source = Path::new(source);
    let target = Path::new(target);
    let job = ffmpeg::Job::new(program, encoder, mode, value)?;
    if mode != "resize" {
        let action = format!("Compress {} with {encoder} at {value}", source.display());
        if approved(source, target, &action)? {
            job.check()?;
            output::convert(&job, source, target)?;
        }
        return Ok(());
    }

    let files = videos(source, extra)?;
    if files.is_empty() {
        event(
            json!({"event":"warning", "message":format!("No video files in {}.", source.display())}),
        )?;
        return Ok(());
    }

    let action = format!("Resize to {value} with {encoder}");
    let mut ready = false;
    let mut failures = Vec::new();
    for (index, input) in files.iter().enumerate() {
        let name = input.file_name().unwrap().to_string_lossy();
        let destination = target.join(format!("Resized {name}"));
        if destination.is_file() {
            event(
                json!({"event":"warning", "message":format!("Skipped existing output: {}.", destination.display())}),
            )?;
            continue;
        }
        if !approved(input, &destination, &action)? {
            continue;
        }
        if !ready {
            job.check()?;
            ready = true;
        }
        event(json!({"event":"batch", "index":index, "count":files.len()}))?;
        if let Err(error) = output::convert(&job, input, &destination) {
            failures.push(format!("{name}: {error}"));
        }
    }
    if !failures.is_empty() {
        return Err(format!(
            "Failed to resize {} video(s).\n{}",
            failures.len(),
            failures.join("\n")
        )
        .into());
    }
    Ok(())
}

fn main() -> ExitCode {
    if let Err(error) = run() {
        eprintln!("{error}");
        return ExitCode::FAILURE;
    }
    ExitCode::SUCCESS
}
