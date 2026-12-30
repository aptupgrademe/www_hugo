# bkp_pull

Pull backups of the Nextcloud instances and the blog onto a dedicated backup
host running AlmaLinux 10.

## Direction: this host pulls

The backed-up servers have **no write access** to the backups. The backup host
opens the SSH connection, reads, and closes it. A compromised web server
therefore cannot delete or encrypt its own backup history — the single most
important property of this setup, and the reason the direction is never
reversed for convenience.

On the far side the key is confined by the backup gate of the `common_ssh`
role (`ssh_backup_gate_enabled: true`): a forced command that only permits the
handful of read operations a backup needs.

## What this role does

- Creates `bkp_root`, `bkp_bin_dir` and `bkp_log_dir`, all mode `0700`, root-owned
- Installs the backup libraries unchanged (`nc_backup_lib.sh`, `blog_backup_lib.sh`,
  `nc_rdiff.sh`, `blog_tar.sh`) — proven scripts, not rewritten
- Renders one wrapper per instance from `bkp_nextcloud_instances` and
  `bkp_blog_instances`; adding an instance is a list entry, not a new script
- Generates an Ed25519 keypair at `bkp_ssh_key` if missing (`regenerate: never`)
  and prints the public key, which then has to be allow-listed on each server
- Renders one systemd service plus timer per instance, and three versioning units
  (Nextcloud rdiff, blog tar, system rdiff)
- Wires every unit to `OnFailure=bkp-backup-failed@%n.service`, which mails the last
  lines of the failing job's log

## What a run does

| Job | Method | Keeps |
|---|---|---|
| Nextcloud, per instance | `rsync` of the web root and the data directory, plus a dump of the database taken on the far side | current state |
| Nextcloud versioning | `rdiff-backup` over the pulled state | `bkp_keep_nextcloud` (default 365 days) |
| Blog, per instance | `rsync` of the site | current state |
| Blog versioning | `tar` archive per run | `bkp_keep_blog_days` dailies, `bkp_keep_blog_months` monthlies |
| System configuration | `rdiff-backup` of the configuration trees | `bkp_keep_system` (default 180 days) |

Timers are staggered and carry `RandomizedDelaySec={{ bkp_randomized_delay }}`
so two jobs never compete for the disk.

## Variables

See `defaults/main.yml`. The instance lists are empty by default: they name
hosts and databases, so the real values belong in the host variables, which are
not part of this repository.

| Variable | Default | Description |
|---|---|---|
| `bkp_root` | `/srv/backup` | Filesystem holding every backup and its history |
| `bkp_bin_dir` | `/opt/bkp-backup` | Where the scripts are installed |
| `bkp_ssh_key` | `/root/.ssh/bkp_pull_ed25519` | Key used to reach the servers |
| `bkp_nextcloud_instances` | `[]` | One entry per Nextcloud instance |
| `bkp_blog_instances` | `[]` | One entry per static site |
| `bkp_keep_*` | see defaults | Retention, in rdiff-backup notation |

## Sizing

Retention is what fills the disk, not the current state: a year of history took
roughly 1.4 times the size of the data it versions. Decide the retention before
choosing the disk, not after.

## Before you trust the timers

1. Allow-list the generated public key on every server, with the backup gate's
   forced command, and keep the key Ansible itself uses in that list.
2. Run each job once by hand and read its log.
3. **Restore something.** A backup nobody has ever restored from is a guess, not
   a backup.
