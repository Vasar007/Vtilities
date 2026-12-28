use crate::{Result, event, ffmpeg::Job};
use serde_json::json;
use std::fs;
use std::io::ErrorKind;
use std::path::Path;
use tempfile::{Builder, TempPath};

fn direct_parent(target: &Path) -> Result<&Path> {
    let parent = target.parent().ok_or("Missing output folder.")?;
    for path in parent.ancestors() {
        let metadata = match path.symlink_metadata() {
            Ok(metadata) => metadata,
            Err(error) if error.kind() == ErrorKind::NotFound => continue,
            Err(error) => return Err(error.into()),
        };
        #[cfg(windows)]
        let linked = {
            use std::os::windows::fs::MetadataExt;
            const REPARSE_POINT: u32 = 0x400;
            metadata.file_attributes() & REPARSE_POINT != 0
        };
        #[cfg(not(windows))]
        let linked = metadata.is_symlink();
        if linked {
            return Err(format!("Cannot use a path through a link: {}.", path.display()).into());
        }
    }
    Ok(parent)
}

pub fn convert(job: &Job, input: &Path, target: &Path) -> Result<()> {
    event(json!({"event":"start"}))?;
    let result = stage(job, input, target);
    event(json!({"event":"finish", "saved":result.is_ok()}))?;
    result
}

fn stage(job: &Job, input: &Path, target: &Path) -> Result<()> {
    match target.symlink_metadata() {
        Ok(_) => return Err(format!("Output already exists: {}.", target.display()).into()),
        Err(error) if error.kind() == ErrorKind::NotFound => (),
        Err(error) => return Err(error.into()),
    }
    let parent = direct_parent(target)?;
    fs::create_dir_all(parent)?;
    let extension = crate::extension(target).ok_or("Missing output extension.")?;
    // Remove only our output and an empty directory, even if another file appears.
    let folder = Builder::new()
        .prefix(".vtilities-")
        .tempdir_in(parent)?
        .keep();
    let result = (|| -> Result<()> {
        let temp = TempPath::try_from_path(folder.join("output").with_extension(extension))?;
        job.encode(input, &temp)?;
        let metadata = temp.symlink_metadata()?;
        if !metadata.is_file() || metadata.len() == 0 {
            return Err(format!("The output file is empty: {}.", target.display()).into());
        }
        // The error owns the temporary file. Release it before removing its directory.
        temp.persist_noclobber(target)
            .map_err(|error| format!("Cannot save {}. {}", target.display(), error.error))?;
        Ok(())
    })();
    if let Err(error) = fs::remove_dir(&folder) {
        event(
            json!({"event":"warning", "message":format!("Could not clean up {}. {error}", folder.display())}),
        )?;
    }
    result
}
