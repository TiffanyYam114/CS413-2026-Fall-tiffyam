# Project explanation

This report explains the local, single-application-process submission. Read it
alongside [API.md](API.md), [STORAGE.md](STORAGE.md) and [TESTING.md](TESTING.md).
[presentation.html](presentation.html) provides presentation slides, and
[PRESENTATION-SCRIPT.md](PRESENTATION-SCRIPT.md) provides a matching numbered
script with live walkthrough directions. The student still needs to review these materials,
understand the code and deliver the presentation personally.

## Architecture and choices

The browser receives account forms and studio assets from Flask on the same
origin as REST and JSON-RPC. `web/auth-adapter.mjs` owns account status and CSRF
tokens; the browser manages HttpOnly cookies. `web/storage-adapter.mjs` owns
library URLs, JSON encoding, pagination and conditional headers. `EditorState`
owns program, collection and case drafts. `execution-client.mjs` separately
sends saved source to `/rpc` and compares formatted outcomes.

```mermaid
flowchart TD
    Browser[Browser: account forms and studio] --> ClientAuth[Authentication adapter]
    Browser --> ClientREST[REST storage adapter]
    ClientREST --> ClientAuth
    ClientAuth --> HTTP[Flask REST routes]
    HTTP --> Auth[Password, session, CSRF and Origin checks]
    Auth --> Argon[Argon2id verifier]
    Auth --> Sessions[Process-local session and CSRF verifiers]
    Auth --> Accounts[(SQLite accounts)]
    HTTP --> Rules[Library validation, revisions and snapshots]
    Rules --> Store[Owner-scoped SQLite storage adapter]
    Store --> Records[(Durable per-user records)]
    Browser --> Execution[Execution client]
    Execution --> RPC[Public Assign07 JSON-RPC]
    RPC --> Parser[Scanner, parser and type checker]
    Parser --> Eval[Bounded interpreter worker]
    Parser --> Compiler[Python and JavaScript compilers]
```

SQLite supplies transactions, foreign keys and a backup API without requiring a
second database server. Its WAL mode allows backup readers while writes occur.
FULL synchronization favors committed-data durability over maximum throughput.
The application uses a process lease and a shared lock to support one local
application process; interpretation uses short-lived child workers. Multiple
application workers are unsupported because sessions and cursors are in memory.

Process-local sessions simplify revocation and prevent backups from reviving
credentials. The tradeoff is mandatory sign-in after a service restart. Same
origin avoids cross-origin cookie/CORS configuration. The supported runner
accepts only loopback HTTP; external HTTPS deployment is outside the required
scope. No external identity provider participates.

For a program save, the storage adapter passes JSON and the current ETag through
the auth adapter. The request carries the browser cookie and an in-memory CSRF
header. Flask checks the session and origin, derives the immutable account ID,
then calls that account's `DatabaseService`. Validation, ownership, uniqueness,
revision checking and the SQL update run inside a transaction. The HTTP success
response is produced only after commit. The editor accepts the returned record
and ETag; it does not mark a rejected mutation as saved.

## Accounts and password verification

Registration trims username whitespace, validates the original trimmed text
against the ASCII alphabet and 3-to-32 length rule, then lowercases it. Checking
before lowercasing prevents a Unicode Kelvin sign from aliasing an ASCII K.
SQLite enforces normalized-name uniqueness. A random UUID account ID is the
owner key; changing a display handle would not change ownership.

The password policy applies NFC normalization and checks 15-to-256 Unicode code
points, including spaces. More than 256 input code points is rejected before
hashing. There are no uppercase/digit/symbol requirements. `auth_policy.py`
contains the documented common/context-specific blocklist and rejects a password
equal to the normalized username repeated three times. The UI supports password
manager autocomplete and paste. The generic registration acknowledgement never
confirms name availability, and registration does not sign the browser in.

`passwords.py` uses argon2-cffi's salted Argon2id hashing and verification APIs.
Defaults are 19,456 KiB memory, two iterations, one lane, a 16-byte salt and a
32-byte hash. The encoded verifier includes algorithm and work parameters.
Successful login upgrades weaker stored factors without lowering stronger ones.
Malformed/unsupported verifiers fail closed; bounded stored parameters prevent
unbounded native allocations. Passwords are never compared using a custom hash.
The earlier ten-sample benchmark measured median hashing of 17.05 ms and
verification of 17.36 ms on this Windows machine. This is a usability measurement,
not a timing-side-channel proof or production load study.

Login normalizes the username/password, looks up the account, and calls the
library verifier. Unknown names still use a real dummy verifier. Wrong passwords,
unknown or disabled accounts and malformed verifiers have equivalent public
errors. Input shape errors remain validation errors. Registration hashes on both
new-name and duplicate-name paths. Account-oriented and peer-network throttles
reduce repeated attempts: registration allows five per ten minutes per name and
peer; sign-in allows twenty per minute per peer, with account-failure delays of
one second after five failures and two after ten. Password change allows ten
per minute per peer and uses the same bounded account-delay approach. Fixed
windows expire; rejected requests do not extend them indefinitely. Shared peer
addresses share limits, and distributed abuse is not solved.

`GET /auth/me` returns only public ID and username. Password change verifies the
current password, validates and hashes the new password, commits the verifier,
revokes all old sessions, and issues a rotated current session/token. A commit
failure returns an error and conservatively revokes sessions. Logout revokes the
server session and expires the cookies.

## Sessions, CSRF and ownership

Each session is generated with `secrets.token_urlsafe(32)` from 32 random bytes.
The server keeps a SHA-256 verifier of that high-entropy value, account ID,
creation/last-activity times, absolute expiry, CSRF verifier/expiry and revocation
state. This use of SHA-256 is for random tokens; user passwords use Argon2id.
Every protected request resolves its cookie on the server. Default expiry is
30 minutes idle and 12 hours absolute. Activity cannot extend the absolute
deadline. Sign-in rotates the session; logout and password change invalidate old
values. Keeping an expired cookie does not keep a session valid.

Cookies use HttpOnly, SameSite=Lax, Path=/ and no Domain. HTTPS uses Secure and
the `__Host-` prefix. Only loopback HTTP testing omits Secure. The configured
host/scheme must match; untrusted forwarding headers cannot weaken this policy.
JavaScript never constructs, reads or persists session IDs. Account passwords
are cleared from forms after requests; CSRF tokens remain only in tab memory.
Application logging excludes credentials, tokens, verifiers and dependency
exception details. Local request access logging is disabled.

Before registration/login, `/auth/csrf` creates an anonymous cookie context and
returns a separate synchronizer token. A non-browser client sends the exact
Origin. A same-origin browser GET may instead provide a matching Referer and
`Sec-Fetch-Site: same-origin`. Unsafe REST calls require both the exact Origin
and `X-CSRF-Token`; the token's verifier must match its live cookie/session
context. Login and password change replace the context. Tokens expire after
15 minutes by default. SameSite is additional protection. The public execution
endpoint does not mutate account/library data and resolves no account identity.

All program/collection/case routes require a server-validated session. An owner
ID in JSON or query parameters cannot select an identity. `OwnerStore` includes
the verified ID in SQL queries. Cases inherit the collection owner. Unknown IDs
and another account's IDs both produce the same 404 without exposing revisions.
Uniqueness is per owner and resource kind, and case names are unique inside a
collection. The 1,000 live-record capacity includes that owner's programs,
collections and cases. The 100-case-per-collection and 100 retained multi-page
snapshot limits also apply within each account's service.

## REST behavior and persistence

`API.md` and OpenAPI specify all auth and library routes, schemas and examples.
Records use immutable IDs, UTC timestamps and positive revisions. Creates return
201 and an ETag; reads return records/lists; deletes return empty 204. Updates
and deletes require the current quoted revision in `If-Match`: missing is 428,
malformed is 400, and stale is 409 with the current revision. A stale response
never silently overwrites the newer record. Failed case operations do not partly
change the parent, order or revision.

Lists are ordered by `(created_at, id)`. A multi-page request captures a deep
copy and fixed page size. Random cursor tokens identify later pages in that
account's `DatabaseService`; they are stable across retries and later edits,
and cannot be replayed by another owner or resource kind. Snapshots last until
application restart, subject to the documented per-account capacity. They do
not have a time-based expiry and do not survive restart.

The initial schema has two tables. `accounts` contains ID, unique normalized
username, encoded password verifier, disabled flag and creation timestamp.
`records` contains ID, owner foreign key, kind, name and JSON payload; uniqueness
is `(owner_id, kind, name)`. A collection's ordered case array is inside its
payload, so case edits and parent revision changes commit together. Payloads
contain public fields, source/expectations, revisions and timestamps; authority
comes from the separate SQL owner column. Sessions, CSRF contexts, rate counters
and cursor snapshots are deliberately absent from the durable schema.

Each connection enables foreign keys, FULL synchronization and secure deletion;
the store uses WAL. Mutations use parameterized SQL inside `BEGIN IMMEDIATE`,
commit on success and roll back on failure. Schema version 1 is installed
atomically in an empty database. Unsupported/unversioned populated stores are
refused without an automatic reset. A successful response means commit has
returned, subject to the local filesystem/device honoring its durability claims.

Online backup uses SQLite's backup API into a separate staged file, not a copy
of a live main file that misses WAL data. It validates schema, integrity,
ownership, records and supported password verifiers before publishing a
standalone snapshot without overwriting an existing backup. Sessions/secrets
are never stored in the database. Backups still contain sensitive password
verifiers and must have restricted access. Windows directory ACLs are an
administrator responsibility; this application does not configure them.

Offline restore requires the app to stop, validates a staged backup, archives
the prior database/sidecars, writes a pending marker and replaces the live
database. An interrupted replacement leaves the marker and blocks startup until
restore completes. Old session cookies cannot revive sessions after restart.
Restoring also restores the backup's password state. See `STORAGE.md` for exact
check, backup, restore and interrupted-restore recovery commands.

## LAMBDA3: scanner, parser and representation

The actual implementation is `Assig07/LAMBDA3/lambda3.py`, with list/option
structures in `basics0.py` and sample libraries in `mylib/`. `_tokens` scans
integers, ASCII names, keywords, operators and punctuation using a regular
expression, ignores spaces/comments, and records offsets. `_Parser` consumes
tokens using recursive descent and operator precedence. Applications, lambdas,
recursive functions, conditionals, declarations and tuples become expression
objects such as `D0Eint`, `D0Evar`, `D0Eop2`, `D0Elam`, `D0Efix` and `D0Eapp`.
The scanner/parser reports `LambdaSyntaxError` with line and column; source is
never treated as Python code or constructor expressions by the API.

`d0exp_typecheck` walks this representation with an environment of type schemes.
`_TypeSolver` supplies fresh meta-variables, substitution and unification with
an occurs check. Literal types include `sint` and `bool`. Addition requires
integer operands; a conditional requires a boolean condition and compatible
branch types; function application unifies the argument with the function's
parameter type. Lambda/fix binders extend scope, annotations impose constraints,
and collection operations constrain their element types. Unbound variables and
incompatible types raise `TypeCheckError` before evaluation.

## LAMBDA3: evaluation, environments and compilation

`d0exp_evaluate` evaluates the checked AST using lexical environments built
from `ENVnil`/`ENVcns`. Variable lookup walks from the newest binding outward.
Ordinary function application is call by value: evaluate the function and
argument, then apply the value. `D0Vlam` captures its defining environment;
application extends that captured environment with the argument binding.
`D0Vfix` also binds the function itself for recursion. A let initializer is
evaluated before extending its environment; sequential declarations see earlier
bindings. A conditional evaluates only its selected branch. Lists, tuples and
other containers have their own value objects; explicit lazy values defer and
memoize their thunk rather than making ordinary application lazy. Formatting
returns strings; closures display `<lam>` or `<fix>` without environment data.

The compiler lowers the same checked AST into ordered instructions and fresh
temporary names. `_PyCompiler` maintains a source-name-to-target-name environment
and emits `_PyAssign`, `_PyDef` and `_PyIf` instructions. Python and JavaScript
emitters render them into their language syntax, with runtime helpers for
containers/formatting and a `_lambda_main` function. `_JSCompiler` selects the
JavaScript representation. The RPC returns generated source; it does not execute
that source. Compiling `1 / 0` succeeds even though running it would fail.

Reproduce a complete small trace with:

```text
python -B -m MySolution.tools.explain_trace
```

Input: `let x = 40 in x + 2 end`. Tokens are `let`, name `x`, `=`, integer `40`,
`in`, name `x`, `+`, integer `2`, `end`, EOF. Its AST is a `D0Elets` containing
`D0Cval('x', D0Eint(40))` followed by
`D0Eop2('+', D0Evar('x'), D0Eint(2))`. The initializer has type `sint`, the type
environment maps `x` to `sint`, and addition returns `sint`. Evaluation binds
`x` to `D0Vint(40)`, finds that binding, evaluates `2`, and returns
`D0Vint(42)`, formatted as `42`.

The generated main bodies, with common runtime helpers omitted here, are:

```python
def _lambda_main():
    _v1 = 40
    _v2 = 2
    _v3 = (_v1 + _v2)
    return _v3
```

```javascript
function _lambda_main() {
  let _v1 = 40;
  let _v2 = 2;
  let _v3 = (_v1 + _v2);
  return _v3;
}
```

`(` fails during parsing; `1 + true` parses but fails type checking. The
JSON-RPC dispatcher validates envelopes/IDs/methods/parameters and returns
syntax `-32010`, type `-32011`, timeout `-32012`, or safe internal `-32603`
errors. Source is limited to 65,536 UTF-8 bytes, and HTTP bodies to 262,144
bytes. Interpretation runs in a killable spawned process with a two-second
deadline including startup, parsing, type checking, evaluation and formatting.
Typecheck/compile run synchronously and have no separate deadline. Batches
process members in sequence; timing out one interpretation does not prevent
later members. Notifications are processed without a response body. There is
no total batch execution-time limit beyond the body limit and per-call deadline.

## Integration and evidence

A case stores its own source snapshot and expected formatted value or error
category. Editing/deleting the original program does not change the case.
Running reloads the saved collection, deep-copies it before any awaits and
invokes real LAMBDA3 per case. Results retain collection ID/revision, case ID,
source and expectation even if a saved case changes during the run. An internal
execution/transport failure cannot count as an expected language error.

On a REST 401 the auth adapter clears its status/token and shows sign-in without
navigation; program/collection/case drafts and ETags remain in memory. Returning
to the same account permits an explicit retry. A different account cannot reuse
the old workspace. A 403 clears the cached CSRF token for the next explicit
attempt. No write is automatically replayed after an ambiguous network error.
Closing/reloading the tab loses unsaved work, and dirty editors trigger a leave
warning. Server records survive restart, while authentication must be repeated.

The test strategy uses real Argon2id and temporary SQLite databases. Auth HTTP
tests verify credential policies, cookies, expiry/revocation, CSRF on every unsafe
route and per-owner access/cursors. Negative fixtures inject time, storage
failures or malformed verifier data; successful verification is real. Retained
Assign09 regression cases exercise authenticated CRUD, validation limits,
pagination and concurrent revision/uniqueness races. Storage tests terminate
actual child processes around commit and restore, inspect integrity and prove
the prior or complete new state, then exercise actual HTTP restart and backup
round trips. These do not simulate physical power loss.

Retained Assign07 RPC tests cover actual arithmetic, recursion, tuples/list
libraries, both compilation targets, syntax/type errors, size limits,
notifications/batches, closure formatting and a real timeout with worker cleanup.
The studio adapter integration and headless browser tests register real fixture
accounts, save/reload programs and run value/syntax/type cases using actual
LAMBDA3. Browser cookie clearing produces a real 401 and proves all three drafts
survive reauthentication; backend tests independently prove actual expiry.
JavaScript unit tests use fake responses/delays for error and immutable-snapshot
cases. The Node cookie jar and crash workers are test-only helpers, with no
production bypass or test-control route. The standalone-copy test proves the
submission works without sibling assignment folders. See TESTING.md for named
tests, commands, counts, dates and observed results rather than treating this
report as proof that a test ran.

## Limits and next improvement

Account deletion is not implemented. Users can delete owned records; an
administrator retires account stores and backups. Deleted records may remain
in old backups until the administrator removes them. There is no email
verification, password reset, MFA, external recovery or identity proofing.
Public deployment and its operations are not part of this required local
submission. POSIX durability branches and physical disk/power failures have
not been exercised on this Windows machine. Public HTTPS/network deployment
is not claimed. The student must still deliver the live explanation and answer
questions; generated slides cannot establish their understanding.

The next improvement would be time-limited pagination snapshots with bounded
eviction: currently snapshots retain memory until restart and eventually reach
their per-account capacity. This would improve long-running local sessions
without weakening ownership or changing stable-page behavior within a stated
lifetime. Before implementation, the API contract and expiry tests would need
to define when an old cursor becomes invalid.

If session checks were absent, an anonymous visitor could call saved-data
routes. Without ownership predicates, signing in would expose others' records.
Without CSRF/Origin checks, cookies could authorize unwanted cross-site writes.
Without revisions, stale saves would lose work. Without transactions, a case
update could partly change a collection. Without a killable deadline, a divergent
program could keep running after an HTTP timeout. These concrete failure modes
are the reasons the project tests each boundary separately.
