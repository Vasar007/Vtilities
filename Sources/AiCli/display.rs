use crate::{Client, Row, Status};
use std::io::{self, IsTerminal, Write};
use std::{sync::mpsc, thread, time::Duration};
use terminal_size::{Height, Width, terminal_size_of};

// A caller can read stdout first and leave a full stderr pipe behind.
pub struct Diagnostics {
    send: mpsc::SyncSender<String>,
    done: mpsc::Receiver<()>,
}

impl Diagnostics {
    pub fn new() -> Self {
        let (send, messages) = mpsc::sync_channel::<String>(64);
        let (finished, done) = mpsc::channel();
        thread::spawn(move || {
            for message in messages {
                if writeln!(io::stderr(), "{message}").is_err() {
                    break;
                }
            }
            let _ = finished.send(());
        });
        Self { send, done }
    }

    pub fn log(&self, message: String) {
        let _ = self.send.try_send(message);
    }

    pub fn finish(self) {
        drop(self.send);
        let _ = self.done.recv_timeout(Duration::from_millis(250));
    }
}

pub struct Display {
    json: bool,
    plain: bool,
    live: bool,
    color: bool,
    height: usize,
    percent: usize,
}

impl Display {
    pub fn new(json: bool, plain: bool, verbose: bool) -> Self {
        let terminal = !plain && std::env::var("TERM").as_deref() != Ok("dumb");
        Self {
            json,
            plain: !terminal || !io::stdout().is_terminal(),
            live: terminal
                && !verbose
                && !json
                && io::stdout().is_terminal()
                && io::stderr().is_terminal(),
            color: terminal && std::env::var_os("NO_COLOR").is_none(),
            height: 0,
            percent: 0,
        }
    }

    fn clear(&mut self, out: &mut impl Write) -> io::Result<()> {
        if self.height > 0 {
            write!(out, "\r\x1b[{}A\x1b[J", self.height)?;
            self.height = 0;
        }
        Ok(())
    }

    pub fn progress(&mut self, rows: &[Row]) -> io::Result<()> {
        if !self.live {
            return Ok(());
        }
        let Some((Width(width), Height(height))) = terminal_size_of(io::stderr()) else {
            return Ok(());
        };
        let mut err = io::stderr().lock();
        self.clear(&mut err)?;
        if width < 12 || height < 2 {
            return err.flush();
        }
        // A retry can return to an earlier stage. Keep the progress bar monotonic.
        self.percent = self.percent.max(percent(rows));
        let width = usize::from(width) - 1;
        let lines = frame(
            rows,
            width,
            false,
            self.color,
            self.percent,
            Some(usize::from(height)),
        );
        for line in &lines {
            writeln!(err, "{line}")?;
        }
        self.height = lines.len();
        err.flush()
    }

    pub fn finish(&mut self, rows: &[Row]) -> io::Result<()> {
        self.finish_to(rows, &mut io::stderr(), &mut io::stdout().lock())
    }

    fn finish_to(
        &mut self,
        rows: &[Row],
        err: &mut impl Write,
        out: &mut impl Write,
    ) -> io::Result<()> {
        let _ = self.clear(err);
        if self.json {
            serde_json::to_writer(&mut *out, rows)?;
            writeln!(out)?;
        } else {
            let width = terminal_size_of(io::stdout())
                .map_or(100, |(Width(w), _)| usize::from(w).saturating_sub(1));
            for line in frame(rows, width, self.plain, self.color, 100, None) {
                writeln!(out, "{line}")?;
            }
        }
        out.flush()
    }
}

fn percent(rows: &[Row]) -> usize {
    rows.iter()
        .map(|row| match row.status {
            Status::Pending => 0,
            Status::Checking => 10,
            Status::Updating | Status::Installing => 45,
            Status::Retrying => 60,
            Status::Verifying => 85,
            _ => 100,
        })
        .sum::<usize>()
        / rows.len().max(1)
}

fn bar(width: usize, percent: usize, plain: bool) -> String {
    if width < 10 {
        return format!("{percent}%");
    }
    let length = (width - 9).min(54);
    let filled = length * percent / 100;
    let (done, rest) = if plain { ("#", "-") } else { ("█", "░") };
    format!(
        "[{}{}] {percent}%",
        done.repeat(filled),
        rest.repeat(length - filled)
    )
}

fn label(client: Client) -> &'static str {
    match client {
        Client::Claude => "Claude Code",
        Client::Codex => "Codex",
    }
}

fn cell(row: &Row, plain: bool) -> String {
    let old = if row.before.is_empty() {
        "?"
    } else {
        &row.before
    };
    let new = if row.version.is_empty() {
        "?"
    } else {
        &row.version
    };
    let arrow = if plain { "->" } else { "→" };
    let icon = match row.status {
        _ if plain => "",
        Status::Updated | Status::Installed => "✓ ",
        Status::Updating | Status::Installing | Status::Retrying => "↻ ",
        Status::Unverified => "! ",
        _ => "",
    };
    match row.status {
        Status::OK => new.to_owned(),
        Status::Unchanged => format!("= {new}"),
        Status::Pending => "-".into(),
        Status::Checking | Status::Missing | Status::Cancelled => row.status.to_string(),
        Status::Skipped => format!("{new} Skipped"),
        Status::Failed => format!("{old} Failed"),
        status => format!("{old} {arrow} {new} {icon}{status}"),
    }
}

fn paint(value: &str, status: Status, color: bool) -> String {
    if !color {
        return value.to_owned();
    }
    let code = match status {
        Status::Updated | Status::Installed | Status::OK => 32,
        Status::Retrying | Status::Unverified | Status::Missing | Status::Cancelled => 33,
        Status::Failed => 31,
        Status::Pending | Status::Unchanged => 90,
        _ => 36,
    };
    format!("\x1b[{code}m{value}\x1b[0m")
}

fn frame(
    rows: &[Row],
    width: usize,
    plain: bool,
    color: bool,
    progress: usize,
    live_height: Option<usize>,
) -> Vec<String> {
    let mut lines = table(rows, width, plain, color && !plain, live_height.is_some());
    if live_height.is_some_and(|height| lines.len() + 1 >= height) {
        lines.clear();
    }
    lines.push(bar(width, progress, plain));
    lines
}

fn table(rows: &[Row], width: usize, plain: bool, color: bool, live: bool) -> Vec<String> {
    let Some(first) = rows.first() else {
        return Vec::new();
    };
    let clients = rows
        .iter()
        .take_while(|row| row.target == first.target)
        .count();
    let machine = rows
        .iter()
        .map(|row| row.target.len())
        .max()
        .unwrap_or(0)
        .max(7);
    let cells: Vec<_> = rows.iter().map(|row| cell(row, plain)).collect();
    let mut widths: Vec<_> = rows[..clients]
        .iter()
        .map(|row| label(row.tool).len())
        .collect();
    for (i, value) in cells.iter().enumerate() {
        let column = &mut widths[i % clients];
        *column = (*column).max(value.chars().count());
    }
    let wide = machine + widths.iter().sum::<usize>() + clients * 2 <= width;
    let mut lines = Vec::new();
    if wide {
        let mut header = format!("{:<machine$}", "Machine");
        for (row, size) in rows.iter().zip(&widths) {
            header.push_str(&format!("  {:<size$}", label(row.tool)));
        }
        lines.push(header.trim_end().to_owned());
    }
    for (site, values) in rows.chunks(clients).zip(cells.chunks(clients)) {
        let name = &site[0].target;
        let mut line = format!("{name:<machine$}");
        if !wide {
            lines.push(if live && name.len() > width {
                format!(
                    "{}…",
                    name.chars()
                        .take(width.saturating_sub(1))
                        .collect::<String>()
                )
            } else {
                name.clone()
            });
        }
        for ((row, value), size) in site.iter().zip(values).zip(&widths) {
            if wide {
                line.push_str("  ");
                line.push_str(&paint(value, row.status, color));
                line.push_str(&" ".repeat(size - value.chars().count()));
            } else {
                let mut text = format!("  {:<12}{value}", label(row.tool));
                if live && text.chars().count() > width {
                    text = format!("  {:<12}{}", label(row.tool), row.status);
                    if text.len() > width {
                        text = row.status.to_string();
                    }
                }
                lines.push(paint(&text, row.status, color));
            }
        }
        if wide {
            lines.push(line.trim_end().to_owned());
        }
    }
    lines
}

#[cfg(test)]
mod tests {
    use super::*;

    fn updating(tool: Client, before: &str, version: &str) -> Row {
        Row {
            target: "PC".into(),
            tool,
            before: before.into(),
            version: version.into(),
            status: Status::Updating,
            message: String::new(),
        }
    }

    #[test]
    fn shows_both_candidates_in_columns_or_stacked() {
        let mut rows = [
            updating(Client::Claude, "1.0.0", "1.1.0"),
            updating(Client::Codex, "2.1.3", "2.2.0"),
        ];
        let progress = percent(&rows);
        assert!((1..100).contains(&progress));
        for width in [52, 100] {
            let lines = frame(&rows, width, true, true, progress, None);
            let text = lines.join("\n");
            assert!(text.is_ascii());
            assert!(!text.contains('\x1b'));
            assert!(text.contains("Claude Code"));
            assert!(text.contains("Codex"));
            assert!(text.contains("1.0.0 -> 1.1.0 Updating"));
            assert!(text.contains("2.1.3 -> 2.2.0 Updating"));
            assert_eq!(lines.iter().filter(|l| l.starts_with('[')).count(), 1);
            let progress_bar = lines.last().unwrap();
            assert!(progress_bar.starts_with("[#") && progress_bar.ends_with('%'));
            assert!(progress_bar.len() <= width);
        }
        rows[0].status = Status::Unverified;
        rows[1].status = Status::Updated;
        assert_eq!(percent(&rows), 100);
    }

    #[test]
    fn losing_the_progress_stream_does_not_discard_results() {
        let mut display = Display::new(true, false, false);
        display.height = 1;
        let mut out = Vec::new();
        let mut broken = &mut [][..];
        display.finish_to(&[], &mut broken, &mut out).unwrap();
        assert_eq!(out, b"[]\n");
    }

    #[test]
    fn unknown_candidate_stays_unknown() {
        let row = updating(Client::Codex, "2.0.1", "");
        assert_eq!(cell(&row, false), "2.0.1 → ? ↻ Updating");
    }

    #[test]
    fn long_values_fit_live_rows_and_survive_final_output() {
        let mut row = updating(
            Client::Codex,
            "1.0.0",
            &format!("1.1.0-{}", "b".repeat(100)),
        );
        row.target = "a".repeat(63);
        let rows = [row];
        let live = frame(&rows, 60, false, false, 45, Some(20));
        assert!(live.iter().all(|line| line.chars().count() <= 60));
        assert!(live[1].ends_with("Updating"));
        let compact = frame(&rows, 60, false, false, 45, Some(3));
        assert_eq!(compact.len(), 1);
        assert!(compact[0].ends_with("45%"));
        let final_text = frame(&rows, 60, true, false, 100, None).join("\n");
        assert!(final_text.contains(&rows[0].target));
        assert!(final_text.contains(&rows[0].version));
    }
}
