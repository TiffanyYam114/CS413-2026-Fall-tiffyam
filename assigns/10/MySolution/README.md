# Password-authenticated LAMBDA-studio

Tasks 1 through 4 are implemented: the studio, account/session/CSRF adapters, private
library REST API, durable SQLite store and real Assign07 LAMBDA3 service run
in one application. All runtime code is contained in this folder.

Accounts and saved records survive restarts. Sessions, CSRF contexts, rate
counters and pagination snapshots are process-local and end on restart.

## Start the studio

Use Python 3.12 or later. From `assigns/10/`, run these PowerShell commands:

```powershell
python -m venv MySolution/.venv
.\MySolution\.venv\Scripts\python.exe -m pip install -r MySolution/requirements.txt
.\MySolution\.venv\Scripts\python.exe -B -m MySolution.database_app
```

Open `http://127.0.0.1:8001/` for the studio, `/register` to create an account,
and `/signin` to sign in. The server also provides `/rpc` and the versioned REST API. Check
`http://127.0.0.1:8001/api/v1/health`. Stop it with Ctrl+C.
The built-in runner accepts only loopback HTTP and disables debug mode,
automatic reloads, and request access logs. Use one application process.
Multiple workers would have different session and cursor stores and are unsupported.
The store holds a process lock until shutdown; another app opening the same database
is refused. Embedded callers and tests release it with
`app.extensions['sqlite_database'].close()` when shutting down.

The server creates `MySolution/data/library.sqlite3` on its first start.
Use a private directory on the local machine. Set appropriate Windows folder
permissions; this code does not manage existing folder ACLs. Restrict access
to the database directory, including its SQLite WAL and shared-memory files.
Database files, backups, local environments, and environment files are ignored
by Git and must not be submitted.

## Backup, restore, and recovery

Run these from `assigns/10/`, using the Python environment with the dependencies
installed. In the README's virtual environment, replace `python` with
`.\MySolution\.venv\Scripts\python.exe`.

Check the store and create a new backup while the app runs:

```text
python -B -m MySolution.storage_cli check
python -B -m MySolution.storage_cli backup --output backups/before-demo.sqlite3
python -B -m MySolution.storage_cli --database backups/before-demo.sqlite3 check
```

Stop the app before restoring that backup:

```text
python -B -m MySolution.storage_cli restore --from backups/before-demo.sqlite3
python -B -m MySolution.storage_cli check
```

Restore validates a staged copy before replacing live data. It preserves the old
database and companion files in a `pre-restore-...` archive. A restore interrupted
around file replacement leaves a marker that blocks startup until restore is
completed. Start the app again and sign in; old sessions and cursors are invalid.
Passwords and records revert to the backup's state.

See [STORAGE.md](STORAGE.md) for `init`, custom paths, schema details, exact
recovery steps, access restrictions, retention, and recovery limits. There are
no HTTP backup or restore routes; these are local administrator commands.

## Review the backend without running tests

Read [API.md](API.md), then follow its complete HTTP examples with an API client
that keeps cookies. Do not paste real passwords into shell history or save them
in request collections. The sequence is:

1. Request `/api/v1/auth/csrf` with `Origin: http://127.0.0.1:8001`. Keep the
   returned CSRF token; let the client handle the anonymous cookie automatically.
2. Register with a new username and a password that meets the policy. Send the
   token in `X-CSRF-Token` and the same Origin. The acknowledgement does not say
   whether the username was available. Registration does not sign you in.
3. Sign in with the same cookie context, Origin, and CSRF header. Replace the
   token with the fresh token in the login response. The client keeps the
   HttpOnly session cookie; do not copy it into a body, URL, or bearer header.
4. Read `/api/v1/auth/me`, then create, list, and read a program. Use the cookie
   automatically. POST, PUT, and DELETE also need Origin and the current token.
5. Change your password, replace the CSRF token, and check that another signed-in
   client has been signed out. Finally POST to `/api/v1/auth/logout`.

A new client without cookies gets JSON `401` on a library route. A valid session
with a missing token gets `403` on a mutation. A second account gets `404` for
the first account's record. Restarting preserves accounts and records but requires
everyone to sign in again. Use the exact configured host: `localhost` and
`127.0.0.1` are different origins.

## How the code fits together

`database_app.py` handles HTTP and applies `auth_http.py` to every registered
REST route. Public routes are explicitly listed. All library routes, including
cases, require authentication. The authentication layer is separate from the
library rules and storage adapter.

`auth_service.py` verifies passwords, resolves sessions, checks CSRF tokens,
rotates and revokes sessions, and applies rate limits. It has no Flask imports.
`auth_policy.py` checks settings and account inputs. `passwords.py` calls the
maintained argon2-cffi library to hash and verify passwords.

`sqlite_store.py` stores accounts and supplies an owner-scoped library adapter.
The owner ID comes from the validated session. Every record query includes it.
The reused Assign09 service applies revisions, uniqueness, case order, and
snapshot rules separately for each account. It cannot execute source code.
Cases are stored as an ordered JSON array inside the collection row. The SQL
owner column is separate from the JSON returned to the client.

```mermaid
flowchart LR
    Browser[Browser studio and account forms] --> ClientAuth[Authentication adapter: status and CSRF]
    Browser --> ClientStorage[REST storage adapter]
    ClientStorage --> ClientAuth
    ClientAuth --> HTTP[REST routes]
    HTTP --> Auth[Password, session, CSRF and Origin checks]
    Auth --> Verifier[Argon2id password verifier]
    Auth --> Accounts[(SQLite accounts)]
    Auth --> Sessions[In-memory session and CSRF verifiers]
    HTTP --> Rules[Assign09 library rules]
    Rules --> Adapter[Owner-scoped storage adapter]
    Adapter --> Records[(SQLite private library records)]
    Records --> Backup[(Validated SQLite backups)]
    Backup --> Restore[Offline restore with prior-store archive]
    Restore --> Records
    Restore --> Accounts
    Browser --> RPC[Public isolated Assign07 RPC]
    RPC --> Lambda[LAMBDA3]
```

For a save, the server first validates the session and CSRF context. It derives
the account ID, checks the owned record and its revision, and writes in one
transaction. It returns success only after commit. A lookup for someone else's
record uses the same response as a missing record, without its ETag or revision.

## Passwords, sessions, and request protection

Usernames are trimmed, compared without case, and stored in lowercase ASCII.
They contain 3–32 letters, digits, underscores, or hyphens and start with a letter
or digit. An independent random account ID is used for ownership.

Passwords use NFC normalization and contain 15–256 Unicode code points. Spaces,
Unicode, paste, and password-manager input are supported by the API. Passwords
are never trimmed. There are no required character categories. The small common
and classroom-specific blocklist is listed in [API.md](API.md).

Argon2id uses 19,456 KiB of memory, two iterations, one lane, a random 16-byte
salt, and a 32-byte hash by default. The encoded verifier includes the work
parameters. Old supported Argon2id hashes are upgraded after a successful login
without lowering stronger settings. Malformed or unsupported verifiers fail
closed. Stored work factors are bounded before native verification to avoid
unbounded allocation from damaged data.

The benchmark on December 11, 2026 used Python 3.15.2 on Windows 11. Ten samples
gave median costs of **17.05 ms for hashing** and **17.36 ms for verification**.
These are measurements on this machine, not a production security guarantee.
To repeat it from `assigns/10/` using your selected Python environment:

```text
python -B -m MySolution.tools.benchmark_passwords
```

Sessions use random 256-bit opaque IDs in HttpOnly cookies. Only SHA-256
verifiers of these random IDs are stored on the server. Passwords use Argon2id;
SHA-256 is used only for high-entropy session/context/token verifiers. Login and
password change rotate the session. Logout revokes it. Password change revokes
the user's other sessions. Idle expiry is 30 minutes and absolute expiry is
12 hours by default. A cookie alone never proves that a session is valid.

CSRF protection uses anonymous contexts before login, then tokens tied to the
authenticated session. Tokens expire after 15 minutes. Bootstrap, login, and
password change return tokens intentionally; `/auth/me`, library responses,
errors, and logs do not. Old tokens fail after rotation or refresh. Every unsafe
REST request also needs the exact Origin. SameSite cookies are an extra check,
not a replacement for CSRF tokens. See API.md for the bootstrap's browser
Referer rule, exact header format, rate limits, and temporary memory caps.

## Configuration and deployment limits

Environment settings and defaults are listed in [API.md](API.md). Set them before
starting the server. For example, in PowerShell:

```powershell
$env:APP_ORIGIN = 'http://127.0.0.1:8001'
$env:DATABASE_PATH = 'data/library.sqlite3'
```

HTTP is accepted only for a loopback origin. HTTPS configuration uses Secure
`__Host-` cookies, without a Domain attribute. Non-loopback HTTP configuration
is rejected. HTTPS needs a properly configured WSGI server; public hosting
is not provided here. Incoming Host and scheme must match the fixed origin.
Local HTTP also rejects non-loopback client addresses. Forwarded headers are
ignored; there is no automatic proxy trust or CORS setup.
Any later proxy must supply trusted transport information and redact sensitive
headers and request data from its own logs. This code does not configure it.

Authentication errors are generic. Unknown users still incur real dummy-password
verification work. There has been no statistical timing-side-channel study.
Client rate limits use the direct peer address. If several users share a peer
address they share its network limit. Failed-account delays are capped at two
seconds and never create a hard login lockout. Counters reset on restart and
do not defend against distributed attackers or service restart abuse.

Application errors return safe JSON without exception text. The supported local
runner does not log request lines, which might contain caller-supplied secrets.
No application code logs passwords, hashes, session IDs, or CSRF tokens. Avoid
adding debug/request logging or running Flask in debug mode.

SQLite uses WAL, `synchronous=FULL`, foreign keys, parameterized queries, and an
initial versioned schema. Tests cover a real HTTP service restart, termination
before/during/after commit, online backup, validated restore, and interruption
before and after restore's file replacement. Do not copy a running WAL database's
main file alone as a backup. Use the commands in [STORAGE.md](STORAGE.md).
Physical power failure and failing storage hardware have not been tested.

Account deletion, email verification, password reset, external account recovery,
MFA, social login, and identity proofing are not implemented. Accounts remain
until the local administrator retires the store. Users can delete their library
records through the API. Backups and pre-restore archives remain until the local
administrator removes them; deleting a live record does not remove older copies.
This is a local classroom system, not a production account service.

## Tests and remaining work

From `assigns/10/`, with the application dependencies installed:

```text
python -B -m unittest discover -s MySolution/tests -t . -v
```

See [TESTING.md](TESTING.md) for requirement-to-test mapping and observed results,
[API.md](API.md) and [openapi.yaml](openapi.yaml) for the contract, and
[AI-TRANSCRIPT.md](AI-TRANSCRIPT.md) for AI assistance. Node.js 22+ runs the
client tests. Chrome, Edge or Chromium runs the browser demonstration; set
`STUDIO_BROWSER` to its executable when automatic detection is unavailable.
Read [EXPLANATION.md](EXPLANATION.md) for the project explanation and open
[presentation.html](presentation.html) in a browser for the 20-slide deck.
Use Previous/Next or arrow keys to navigate. The separate
[PRESENTATION-SCRIPT.md](PRESENTATION-SCRIPT.md) matches every slide by number
and title. Review both files and deliver the live presentation
yourself. [SUBMISSION-CHECKLIST.md](SUBMISSION-CHECKLIST.md) records the mandatory
requirement audit and distinguishes prepared work from human delivery.

## Studio walkthrough

1. Open `/register`. Choose a fresh username and a password meeting the policy.
   Registration deliberately gives the same acknowledgement for an available
   or duplicate username. Sign in using the application form.
2. Name a program, enter `40 + 2`, and save. Reload the page, choose the saved
   program, and open it to verify the saved source.
3. Create and save a collection. Add a case with source `40 + 2` and formatted
   value `42`. Add another with source `(` and expected Syntax error. Click
   **Run saved cases**. Both pass through the real LAMBDA3 service. Expand
   **View snapshot** to see the case ID, collection revision and source used.
4. Edit the program or a case without saving. Sign out, then sign in again
   with the same account: drafts remain. An expired session or server `401`
   shows the same sign-in form without navigation. Save explicitly after
   signing in; failed writes are never automatically replayed.
5. Change the password from the account panel. Other sessions are revoked;
   the current session and CSRF token rotate. Sign out when done.

Drafts exist only in tab memory: navigation, reload and closing the tab lose
unsaved work. The browser warns before leaving with dirty editors. Signing in
as a different account is refused for an existing workspace; save or copy
work, then reload to switch. No application local/session storage is used.
Passwords are cleared from forms after each account request. Cookie handling
belongs to the browser; JavaScript never reads the HttpOnly session identifier.
CSRF tokens are held in memory and refreshed before expiry. A 403 clears the
cached token and displays the server message; the next explicit attempt
bootstraps a fresh token. Separate tabs can refresh the shared CSRF context,
so a retry may be needed. Network, validation, rate-limit and stale-write
errors leave drafts intact. A stale revision requires reviewing/reloading the
server copy; it is never silently overwritten.

The database service only stores source/expectation snapshots. The separate
execution client sends saved source to `/rpc`; the Assign07 dispatcher invokes
real parsing, type checking and bounded evaluation. Each run captures its
collection before awaiting execution, so later case edits cannot relabel its
results. See [Assig07/RPC.md](Assig07/RPC.md) for source, body and execution
limits. No external identity provider or second service process is required.
