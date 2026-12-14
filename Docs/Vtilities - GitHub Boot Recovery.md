# GitHub bot key recovery on Linux

Use this option on a Linux host without user credentials in systemd.
The system service restores the key to the kernel keyring before the user manager starts.
It runs as the target user without network access. The controller does not need to be online at boot.

## Configure one host

The target needs systemd with encrypted credentials, OpenSSL, Node.js, Python 3 and `libkeyutils.so.1`.
The controller needs a separate SSH alias for root. Check the SSH host key before the first connection.
Keep the host key and the encrypted credential out of backups that other users can read.

Add a target like this one to the controller profile. Replace each example value.

```json
{
  "hosts": {
    "buildhost": {
      "hostname": "buildhost",
      "user": "worker",
      "recovery": {
        "admin": "buildhost-admin",
        "uid": 1200,
        "service": "example-app-key",
        "credential": "example-app.cred"
      }
    }
  }
}
```

On the target, add this section to the profile. Use the numeric GitHub App ID for `app_id`.
The app ID, bot user ID and installation ID are different values.

```json
{
  "kernel": {
    "hostname": "buildhost",
    "uid": 1200,
    "app_id": 123456
  }
}
```

## Install the service

1. Copy the [service template](../Templates/GitHubBot.service.template) outside Git.
2. Replace `{{USER}}`, `{{UID}}` and `{{HOME}}` with the Linux user, numeric user ID and absolute home path.
3. Replace `{{INSTALL_DIR}}` with the relative installation path. Replace `{{CREDENTIAL}}` with the credential filename.
4. Save the unit in `/etc/systemd/system/` as the service name with the suffix `.service`. Use root ownership and mode 0644.
5. Check the unit with `systemd-analyze verify`. Run `systemctl daemon-reload` as root.
6. Make sure that `/etc/credstore.encrypted` exists with root ownership and mode 0700.
7. Import the key from the controller with [the setup command](Vtilities%20-%20GitHub%20Bot.md#keys-and-recovery).

The import encrypts the key on the target, checks the fingerprint and enables the service.
The encryption key and ciphertext reside on the same host. Disk encryption protects both at rest.

## Recover after an interruption

Run this command on the controller. It checks the public fingerprint before it activates a pending credential.

```powershell
./Invoke-GitHubBot.ps1 -Setup --restore buildhost
```

If no encrypted copy matches, repeat the import with the same PEM before a reboot.
If the host lost its encryption key, issue a replacement app key for that host.
After recovery, run `status` as the target user.
