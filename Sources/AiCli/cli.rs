use crate::{Action, Client, Kind, Request};
use clap::{Args, Parser, Subcommand};
use regex::Regex;
use serde::{Deserialize, Deserializer};
use std::collections::{BTreeSet, HashSet};
use std::path::{Path, PathBuf};
use std::{env, fs, io};

pub(crate) struct Plan {
    pub sites: Vec<Request>,
    pub jobs: usize,
    pub json: bool,
    pub plain: bool,
    pub verbose: bool,
    pub dry_run: bool,
    pub yes: bool,
}

#[derive(Parser)]
#[command(
    name = "vtilities-ai",
    version,
    about = "Check and update Claude Code and Codex on Windows and Linux",
    after_help = "Without --target or --all, only the local machine is selected.\n\
                  Examples:\n  vtilities-ai versions --all --json\n  \
                  vtilities-ai update --target server --tool codex --dry-run\n  \
                  vtilities-ai install codex --target linux --yes"
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Read installed versions without making changes.
    Versions(Clients),
    /// Update installed clients and check their versions.
    Update {
        #[command(flatten)]
        clients: Clients,
        #[command(flatten)]
        write: WriteOptions,
    },
    /// Install a missing Codex client on Linux, WSL or SSH.
    Install {
        #[arg(value_parser = ["codex"])]
        client: String,
        #[command(flatten)]
        options: Options,
        #[command(flatten)]
        write: WriteOptions,
    },
}

#[derive(Args, Default)]
struct WriteOptions {
    /// Read versions without starting updates or installations.
    #[arg(long, conflicts_with = "yes")]
    dry_run: bool,
    /// Approve the selected changes without a prompt.
    #[arg(long)]
    yes: bool,
}

#[derive(Args)]
struct Clients {
    /// Select a client. Repeat or separate with commas. Defaults to both.
    #[arg(long, value_enum, value_delimiter = ',')]
    tool: Vec<Client>,
    #[command(flatten)]
    options: Options,
}

#[derive(Args)]
struct Options {
    /// Read targets from a JSON file [default: ~/.vtilities/Targets.json].
    #[arg(long, value_name = "FILE")]
    config: Option<PathBuf>,
    /// Select names or aliases. Repeat or separate with commas.
    #[arg(long, value_delimiter = ',', value_name = "NAME")]
    target: Vec<String>,
    /// Select every configured target.
    #[arg(long, conflicts_with = "target")]
    all: bool,
    /// Maximum concurrent targets (1-32). Use 1 for sequential execution.
    #[arg(long, default_value_t = 4, value_parser = clap::value_parser!(u16).range(1..=32))]
    jobs: u16,
    /// Time limit per operation in seconds (1-3600).
    #[arg(long, default_value_t = 600, value_parser = clap::value_parser!(u64).range(1..=3600))]
    timeout: u64,
    /// Print machine-readable results on stdout.
    #[arg(long)]
    json: bool,
    /// Use plain text without live updates.
    #[arg(long, conflicts_with = "json")]
    plain: bool,
    /// Show client diagnostics on stderr.
    #[arg(long)]
    verbose: bool,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "PascalCase")]
struct Target {
    name: String,
    kind: String,
    #[serde(default)]
    aliases: Vec<String>,
    #[serde(default, deserialize_with = "explicit_string")]
    host: Option<String>,
    #[serde(default, deserialize_with = "explicit_string")]
    user: Option<String>,
}

// An explicit null must not silently select the default SSH account.
fn explicit_string<'de, D: Deserializer<'de>>(input: D) -> Result<Option<String>, D::Error> {
    String::deserialize(input).map(Some)
}

fn load(config: Option<&Path>) -> Result<Vec<Target>, String> {
    let path = match config {
        Some(path) => path.to_owned(),
        None => env::home_dir()
            .filter(|home| home.is_absolute())
            .ok_or("Cannot find the home directory. Specify --config.")?
            .join(".vtilities/Targets.json"),
    };
    match fs::read_to_string(&path) {
        Ok(text) => serde_json::from_str(text.trim_start_matches('\u{feff}'))
            .map_err(|error| format!("Invalid target file {}: {error}", path.display())),
        Err(error) if config.is_none() && error.kind() == io::ErrorKind::NotFound => {
            Ok(vec![Target {
                name: "PC".into(),
                kind: "Local".into(),
                aliases: vec![],
                host: None,
                user: None,
            }])
        }
        Err(error) => Err(format!("Cannot read {}: {error}", path.display())),
    }
}

impl Options {
    fn select(
        self,
        targets: Vec<Target>,
        action: Action,
        tools: Vec<Client>,
        write: WriteOptions,
    ) -> Result<Plan, String> {
        if targets.is_empty() {
            return Err("The target list is empty.".into());
        }
        let name_pattern = Regex::new(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}$").unwrap();
        let host_pattern = Regex::new(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$").unwrap();
        let user_pattern = Regex::new(r"^[a-z_][a-z0-9_-]*$").unwrap();
        let mut names = HashSet::new();
        let mut destinations = HashSet::new();
        let mut wanted: BTreeSet<_> = self.target.iter().map(|s| s.to_ascii_lowercase()).collect();
        let mut sites = vec![];
        for target in targets {
            let kind = match target.kind.as_str() {
                "Local" => Kind::Local,
                "WSL" if cfg!(windows) => Kind::Wsl,
                "WSL" => return Err("WSL targets require Windows.".into()),
                "SSH" => Kind::Ssh,
                _ => return Err("Kind must be Local, WSL or SSH.".into()),
            };
            let mut selected = self.all || (self.target.is_empty() && kind == Kind::Local);
            for name in std::iter::once(&target.name).chain(&target.aliases) {
                let key = name.to_ascii_lowercase();
                if !name_pattern.is_match(name) || !names.insert(key.clone()) {
                    return Err(format!(
                        "Invalid or duplicate target name or alias {name:?}."
                    ));
                }
                selected |= wanted.remove(&key);
            }
            if kind != Kind::Ssh && target.host.is_some() {
                return Err(format!(
                    "Host is only valid for SSH targets: {}.",
                    target.name
                ));
            }
            let host = target.host.unwrap_or_default();
            if kind == Kind::Ssh && !host_pattern.is_match(&host) {
                return Err(format!("Invalid SSH host alias for {}.", target.name));
            }
            if target
                .user
                .as_ref()
                .is_some_and(|s| !user_pattern.is_match(s))
            {
                return Err(format!("Invalid user name for {}.", target.name));
            }
            if !destinations.insert((target.kind, host.to_ascii_lowercase())) {
                return Err(format!("Duplicate destination for {}.", target.name));
            }
            if selected {
                sites.push(Request {
                    target: target.name,
                    kind,
                    host,
                    user: target.user.unwrap_or_default(),
                    tools: tools.clone(),
                    action,
                    timeout: self.timeout,
                });
            }
        }
        if let Some(name) = wanted.first() {
            return Err(format!("Unknown target {name:?}."));
        }
        if sites.is_empty() {
            return Err("No local target configured. Select --target or --all.".into());
        }
        Ok(Plan {
            sites,
            jobs: usize::from(self.jobs),
            json: self.json,
            plain: self.plain,
            verbose: self.verbose,
            dry_run: write.dry_run,
            yes: write.yes,
        })
    }
}

pub(crate) fn parse() -> Result<Plan, String> {
    let cli = Cli::parse();
    let (action, clients, write) = match cli.command {
        Command::Versions(clients) => (Action::Version, clients, WriteOptions::default()),
        Command::Update { clients, write } => (Action::Update, clients, write),
        Command::Install { options, write, .. } => (
            Action::Install,
            Clients {
                tool: vec![Client::Codex],
                options,
            },
            write,
        ),
    };
    let tools = [Client::Claude, Client::Codex]
        .into_iter()
        .filter(|client| clients.tool.is_empty() || clients.tool.contains(client))
        .collect();
    let targets = load(clients.options.config.as_deref())?;
    clients.options.select(targets, action, tools, write)
}

#[cfg(test)]
mod tests {
    use super::*;

    const TARGETS: &str = r#"[
        {"Name":"Server","Kind":"SSH","Host":"example.invalid","Aliases":["Remote"]},
        {"Name":"Laptop","Kind":"Local"}
    ]"#;

    fn select(args: &[&str], data: &str) -> Result<Vec<String>, String> {
        let args = ["vtilities-ai", "versions"]
            .into_iter()
            .chain(args.iter().copied());
        let cli = Cli::try_parse_from(args).map_err(|error| error.to_string())?;
        let Command::Versions(clients) = cli.command else {
            unreachable!()
        };
        let targets = serde_json::from_str(data).map_err(|error| error.to_string())?;
        let plan = clients.options.select(
            targets,
            Action::Version,
            vec![Client::Codex],
            WriteOptions::default(),
        )?;
        Ok(plan.sites.into_iter().map(|site| site.target).collect())
    }

    #[test]
    fn only_explicit_selection_can_reach_another_machine() {
        assert_eq!(select(&[], TARGETS).unwrap(), ["Laptop"]);
        assert_eq!(select(&["--all"], TARGETS).unwrap(), ["Server", "Laptop"]);
        assert_eq!(
            select(
                &["--target", "laptop,REMOTE", "--target", "Server"],
                TARGETS
            )
            .unwrap(),
            ["Server", "Laptop"]
        );
        assert!(select(&["--target", "laptop,typo"], TARGETS).is_err());
        assert!(select(&["--target", "laptop,"], TARGETS).is_err());
        assert!(
            select(
                &[],
                r#"[{"Name":"Server","Kind":"SSH","Host":"example.invalid"}]"#
            )
            .is_err()
        );
    }

    #[test]
    fn validate_unselected_targets_before_execution() {
        for bad in [
            r#""Host":"-V""#,
            r#""Host":"x","User":[""]"#,
            r#""Host":"x","User":null"#,
            r#""Host":"x","User":"""#,
            r#""Host":"x","User":"-""#,
            r#""Host":"x","Aliases":["laptop"]"#,
            r#""Host":"EXAMPLE.INVALID""#,
            r#""Host":"x","BinDirectory":"unexpected""#,
        ] {
            let data = format!(
                r#"{},{{"Name":"Third","Kind":"SSH",{bad}}}]"#,
                TARGETS.trim_end_matches(']')
            );
            assert!(select(&[], &data).is_err(), "{bad}");
        }
    }

    #[test]
    fn invalid_options_do_not_start_a_command() {
        for args in [
            vec!["versions", "--yes"],
            vec!["update", "--all", "--target", "PC"],
            vec!["update", "--dry-run", "--yes"],
            vec!["update", "--jobs", "0"],
            vec!["update", "--jobs", "33"],
            vec!["versions", "--timeout", "0"],
            vec!["versions", "--timeout", "3601"],
            vec!["update", "--tool", "codex,"],
            vec!["install", "claude"],
        ] {
            assert!(Cli::try_parse_from(std::iter::once("vtilities-ai").chain(args)).is_err());
        }
    }
}
