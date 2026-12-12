# Durable storage and recovery

The library uses a real SQLite database. A successful save means its transaction
has committed. Accounts, password verifiers, owner IDs, programs, collections,
ordered cases, timestamps, and revisions survive application restart.

A transaction treats a group of changes as one unit. Commit makes that unit
permanent; rollback undoes it. SQLite may keep recent committed changes in a
`-wal` file before copying them into the main database. The `-shm` file helps
coordinate access to that log. The backup command includes committed data even
when it is still in the log.

Sessions, CSRF contexts, rate counters, and list snapshots remain in memory.
They end when the application stops. They are not included in any backup, so
restoring a backup cannot bring a login session back to life.

## Commands

Run commands from `assigns/10/`, using the Python environment with the application
dependencies installed. If you followed the README's virtual-environment setup,
replace `python` below with `.\MySolution\.venv\Scripts\python.exe` in PowerShell.

Relative paths are resolved from `MySolution/`, even though the commands run
from `assigns/10/`. Defaults are `data/library.sqlite3` for the database and
`backups/` for backups. `DATABASE_PATH` and `BACKUP_DIR` can change these defaults.
Global flags such as `--database` go before the command name.

| Command | Purpose | Can the application stay running? |
| --- | --- | --- |
| `init` | Set up the initial schema or check an existing version 1 database | No |
| `check` | Check SQLite integrity, schema, ownership, and stored records | Yes |
| `backup` | Create and validate a standalone database snapshot | Yes |
| `restore` | Validate a snapshot, preserve the old store, and replace live data | No |

Set up a new store, or check the current schema while the app is stopped:

```text
python -B -m MySolution.storage_cli init
```

Check a running or stopped store:

```text
python -B -m MySolution.storage_cli check
```

Create a backup while the app is running:

```text
python -B -m MySolution.storage_cli backup --output backups/before-demo.sqlite3
```

Choose a new filename each time. The command refuses to overwrite an existing
backup. If `--output` is omitted, it generates a timestamped filename in
`BACKUP_DIR`. The backup cannot use the live database or one of its companion
files as its destination.

Check that backup separately, before deciding to restore it:

```text
python -B -m MySolution.storage_cli --database backups/before-demo.sqlite3 check
```

Successful commands print JSON with `status: "ok"`, schema version, and counts
of accounts, programs, collections, and cases. Backup and restore also print
the output paths. They do not print names, source text, hashes, cookies, or
tokens. Failed commands return exit code 1 with a safe error message.

## Restore a backup

1. Stop the application with Ctrl+C. Stop other tools that directly open the live
   SQLite file. Leave the backup file separate from the live database.
2. Check the backup with the command above. If it fails, choose another backup;
   do not replace the live store with it.
3. Restore the checked file:

   ```text
   python -B -m MySolution.storage_cli restore --from backups/before-demo.sqlite3
   python -B -m MySolution.storage_cli check
   ```

4. Start the application again and sign in. Reload saved programs and collections.
   All users must sign in again. Old session cookies and cursors are invalid.

The restore command checks a fresh staged snapshot again before changing live
data. A bad schema, broken ownership link, corrupt SQLite file, or invalid saved
record causes it to stop. It does not replace the live file in that case.

Before replacement, restore copies the existing database and any WAL, shared-memory,
or rollback-journal files into a new `pre-restore-...` directory inside `BACKUP_DIR`.
It prints this directory as `previous_store`. This keeps the prior state available
even if the prior database was corrupt. Keep any companion files together with
that archived database. A corrupt prior store is a recovery artifact, not a
validated backup.

Restore then creates a `.restore-pending` marker, removes the old live companion
files, atomically replaces the main database file, and checks the result. It
removes the marker only after those steps succeed. Old WAL data cannot be applied
to the replacement file. The backup itself is left unchanged.

Restoring also restores the account state from the backup, including the password
verifiers. A password changed after the backup will therefore revert to its older
value. Newer records and accounts will be absent. The process does not restore
old sessions. Plan any needed password changes after recovery.

## If a process stops unexpectedly

For an ordinary application crash, start with:

```text
python -B -m MySolution.storage_cli check
```

SQLite reads committed WAL data and ignores incomplete transactions. If checks
pass, start the application and sign in again. If checks fail, keep the original
files and use the validated backup/restore steps above. Do not delete a crashed
store's WAL file to try to repair it; it may hold committed data.

If the process was interrupted during restore, startup refuses to open a store
with a `.restore-pending` marker. Keep the backup and all `pre-restore-...`
directories. With the application stopped, rerun the restore command using a
known good backup:

```text
python -B -m MySolution.storage_cli restore --from backups/before-demo.sqlite3
python -B -m MySolution.storage_cli check
```

The retry creates another validated snapshot and finishes the replacement. Do not
delete the marker to bypass this check. A killed restore may also leave a private
temporary `.sqlite3` staging file; it is not evidence that restore completed.

The `.service.lock` file uses an operating-system lock to allow one application
process per database. Restore takes the same lock, so it refuses to run over an
active app. A separate `.maintenance.lock` serializes maintenance commands on the
same file while allowing online backup and checks. The OS releases locks when a
process exits or is killed. Lock files remaining on disk are normal; do not delete
them to bypass a running process. External SQLite programs do not honor these
application locks, so close them before restore.

## Schema and transaction design

The initial schema is version 1, tracked by `PRAGMA user_version`:

| Table | Stored fields and rules |
| --- | --- |
| `accounts` | Immutable opaque ID, unique normalized username, Argon2id verifier, disabled flag, creation timestamp |
| `records` | Record ID, owner ID, kind (`programs` or `collections`), name, JSON record payload; unique name per owner and kind |

`records.owner_id` is a foreign key to `accounts.id`. The owner never comes from
a request body. Public payloads keep the Assign09 format and do not include owner
IDs. A collection payload contains its ordered cases, including independent source
snapshots and expected values/errors. Editing or deleting a program does not change
saved cases. Deleting a collection removes its cases with the same row mutation.

Keeping cases in one collection row makes case changes, order, and collection
revision one atomic write. It also means editing a case rewrites the collection
payload. Collections are limited to 100 cases. Programs, collections, and cases
count toward the 1,000-live-record limit per account.

Every library operation uses a transaction. Ownership, revision, uniqueness,
capacity, and the complete mutation are checked under `BEGIN IMMEDIATE`. Commit
happens before an HTTP success response. Failed SQL or commit returns an error
and rolls back. Concurrent edits with the same revision cannot both succeed.
Reads and snapshot capture return consistent copies. Later pages stay tied to
the captured copies and their account; these memory snapshots end on restart.

Every application connection enables foreign keys and `synchronous=FULL`.
The database uses WAL journaling. SQL values use parameters. Source remains text;
storage never parses or executes LAMBDA code.

Startup and `init` install an empty version 0 store's version 1 schema in one
transaction. Existing version 1 data is kept and its schema is checked. This is
the project's initial-schema strategy; there is no later version migration yet.
An unknown version or a nonempty unversioned store is refused. It is never reset
or silently downgraded. Future schema changes need an explicit numbered migration,
an earlier backup, and tests for both success and rollback.

## What checks and backups include

`check` uses one consistent read transaction. It runs `PRAGMA integrity_check`
and `PRAGMA foreign_key_check`, then checks the schema, required uniqueness and
ownership constraints, account IDs/usernames/timestamps, supported password-verifier
parameters, record shapes, ID/name consistency, source byte limits, case names and
IDs, and per-account capacity. It does not know users' passwords and cannot prove
that a verifier matches a particular password.

Backup uses SQLite's backup API, so committed WAL changes are included even while
the app is running. It validates the result, removes unused pages, and publishes
a standalone file that needs no WAL or shared-memory companion. Publication does
not overwrite existing files. This uses a hard link from a temporary file in the
same output directory; use a local filesystem that supports hard links, such as
NTFS on Windows. An unsupported filesystem makes the command fail.

Backups include private source, account data, and sensitive password verifiers.
They include no session records, CSRF state, deployment keys, or environment files;
those are not in the persistent store. The tools copy database data, not a project
directory. Backups are not encrypted by these tools.

New files use owner-only modes on systems that support POSIX permissions. Use a
restricted local directory, and set appropriate Windows folder permissions.
Existing folder permissions are not rewritten by this tool. Protect the live
database, its companion files, backups, and pre-restore archives equally.

Backups and recovery archives are retained until the local administrator removes
them. Deleting a live record does not remove older backup copies. Account deletion
is not implemented; accounts remain until the administrator retires the store.
Decide when classroom data and its backups will be retired. Never submit databases,
backups, staging files, or account credentials.

## Evidence and limits

[TESTING.md](TESTING.md) maps the requirements to the storage tests. They include
a real HTTP server restart, actual child-process termination before/during/after
commit, online backup during HTTP writes, corrupt-backup rejection, restore with
password and library data, and process termination on both sides of restore's
file replacement. All tests use isolated temporary data.

These tests exercise process crashes, not a physical power failure or failing
storage hardware. SQLite durability still depends on the filesystem and device
honoring writes. The tooling syncs files before publishing and syncs directories
where supported; Windows directory sync is not provided by this code. Browser
workflows and real LAMBDA3 integration have their own passing checks in
[TESTING.md](TESTING.md). Public deployment is outside the required local scope.
