# LAMBDA-studio API contract

## Purpose and scope

This is the Assignment 10 contract for REST API version 1.0. It extends the
student's Assignment 09 contract. Tasks 1–3 now provide the contract and
password-authenticated backend. The backend includes SQLite accounts and an
owner-scoped library adapter so all library routes can enforce access checks.
Schema setup, integrity checks, online backups, and validated offline restore
are implemented. The studio account screens and real LAMBDA3 integration remain
for Task 4. See [README.md](README.md) for
startup instructions and [TESTING.md](TESTING.md) for checks that were run.

The application lets users register, sign in, and save private programs and
test collections. Accounts and saved records must survive service restarts.
Sessions and pagination cursors do not survive restarts. The library stores
source as text; the separate LAMBDA3 service runs it.

The normal deployment is one Python 3.12+ application process. Serve the studio,
REST API, and forwarded `/rpc` endpoint from the same origin. Local examples use
`http://127.0.0.1:8001`. HTTPS is required outside loopback development.

## Public and protected routes

The public pages and assets are `/`, `/signin`, `/register`, and `/studio/...`.
Loading a page does not grant access to saved data. The public API routes are
health, CSRF bootstrap, registration, and login. `/rpc` is also public, but is
a separate execution service with no account or library access.

Logout, current-user lookup, password change, and **every library route** require
a valid server session. This includes nested case routes. The server returns
JSON `401` for a bad or missing session, without redirecting to a sign-in page.

Paths in the table below are relative to `/api/v1`. A dash means no body.
Schemas are defined in [openapi.yaml](openapi.yaml), under `components.schemas`.
All auth responses use `Cache-Control: no-store`.

| Method | Path | Access | Request schema | Required checks | Success and response schema |
| --- | --- | --- | --- | --- | --- |
| GET | `/health` | Public | - | None | `200 HealthResponse` |
| GET | `/auth/csrf` | Public bootstrap | - | Origin check described below | `200 CsrfResponse` |
| POST | `/auth/register` | Before sign-in | `Credentials` | Origin, CSRF, rate limit | `200 RegistrationResponse` |
| POST | `/auth/login` | Before sign-in | `LoginInput` | Origin, CSRF, rate limit | `200 LoginResponse`; session cookie |
| POST | `/auth/logout` | Signed in | - | Session, Origin, CSRF | `204`; clear cookies |
| GET | `/auth/me` | Signed in | - | Session | `200 AccountResponse` |
| PUT | `/auth/password` | Signed in | `PasswordInput` | Session, Origin, CSRF, current password, rate limit | `200 LoginResponse`; rotated cookie |

## Usernames and passwords

The server trims surrounding username whitespace, checks the result, and stores
lowercase ASCII. Accept 3–32 ASCII letters, digits, underscores, or hyphens; the
first character must be a letter or digit. Reject raw username input over 256
Unicode code points before trimming. For example, ` Alice ` and `alice` refer
to the same username. Usernames are unique across accounts.

Each account gets a separate, immutable, opaque ID. The username is a handle,
not the owner key. The public account shape is exactly:

```json
{"id":"userA","username":"alice"}
```

Registration takes exactly `username` and `password`. A valid new username and
a valid username that is already in use receive the same `200` body:

```json
{"message":"If this username can be registered, the account is ready. Try signing in or choose another username."}
```

Only a new username creates an account. Registration does not sign the user in,
return an account ID, or change an existing password. The UI must show the same
message in both cases. Check the input and password policy before checking name
availability. Invalid username syntax returns `400 invalid_request`; password
policy errors return `400 password_rejected`, regardless of name availability.
Avoid a quick duplicate-name path that would reveal availability through timing.

Password rules for registration and the new password in a password change:

- Reject input over 256 Unicode code points before hashing. Apply Unicode NFC,
  then require 15–256 code points. Never truncate a password.
- Allow spaces, printable characters, and Unicode. Do not trim passwords or
  require uppercase letters, digits, or symbols. Allow paste and autofill.
- Reject a password if its NFC form, compared case-insensitively, is one of
  `passwordpassword`, `password123456789`, `123456789012345`,
  `qwertyuiopasdfgh`, `letmeinletmeinletmein`, `lambda-studio-password`,
  `lambda-studio-2026`, or `cs413-fall-2026-password`.
  Also reject an exact match to the normalized username repeated three times.
  This is the initial classroom blocklist, not a complete breached-password list.
- Use an actionable message such as `Choose a less common password. Try a longer
  phrase with unrelated words.` or `Use 15 to 256 Unicode characters.`

Login takes exactly `username` and `password`. Apply the same username and NFC
normalization. A wrong password, unknown username, disabled account, or malformed
stored verifier produces the same `401 invalid_credentials` body:

```json
{"error":{"code":"invalid_credentials","message":"Sign-in failed. Check your username and password."}}
```

An empty or oversized login password also fails generically and is never hashed.
Malformed JSON, unknown fields, and wrong field types still return `400`.
For a well-formed unknown username, verify against a fixed dummy Argon2id hash
with the same work factor to avoid a fast account-existence check. Use the
hashing library's verification function and fail closed on unsupported hashes.

Password change takes exactly `current_password` and `new_password`. Verify the
current password before checking the new password policy. A wrong current
password returns `401 invalid_credentials` with the message
`The current password could not be verified.` The account ID always comes from
the session. On success, commit the new hash, revoke every old session, and
create a rotated current session and CSRF token. The response has the same shape
as login. If creating the new session fails, return an error and require sign-in
again; never leave old sessions valid after changing the password.

Use a maintained Argon2id library with at least 19,456 KiB memory, two iterations,
and one lane, and a fresh library-generated salt for each password. Store the
encoded verifier with its algorithm and work parameters. Rehash after successful
login when stored parameters need an upgrade. Never store plaintext or reversible
passwords, or use SHA-256 alone for passwords. Benchmark the selected parameters
on the target machine and record the measured cost when implementation is done;
the initial benchmark measured 17.05 ms for hashing and 17.36 ms for verification
(median of 10 samples on this Windows machine). See README.md for details.

## Sessions and cookies

After successful login, create a fresh 32-byte cryptographically random opaque
session ID using the standard library's secure random facility. Store only its
SHA-256 verifier in process memory, with account ID, creation time, last activity,
absolute expiry, and revocation state. Hashing a high-entropy session ID is
different from password hashing; passwords still require Argon2id.

Resolve the cookie on every protected request. Reject missing, malformed,
unknown, expired, or revoked values. Enforce a 30-minute idle timeout and a
12-hour absolute lifetime on the server. Valid authenticated requests refresh
last activity, including safe reads, but never extend the absolute deadline.
GET routes do not change accounts or library records. Server session bookkeeping
and CSRF bootstrap are the only read-side state updates.

Successful login replaces and revokes any session presented by that browser.
Password change revokes all sessions, then retains a freshly rotated current
session. Logout revokes the current session and clears the session and anonymous
CSRF cookies. Expiration is checked even if the browser still has a cookie.
All sessions and CSRF contexts are lost on application restart or restore.

For HTTPS, the session cookie is:

```http
Set-Cookie: __Host-lambda_session=<opaque-session>; Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age=43200
```

Loopback-only HTTP development uses `lambda_session` with `HttpOnly`,
`SameSite=Lax`, `Path=/`, and `Max-Age=43200`, without `Secure`. This exception
is allowed only when both the listener and configured origin are loopback.
Never set `Domain`. On logout, expire the matching cookie with `Max-Age=0`
and the same path and security attributes. Reject conflicting duplicate session
cookies. Only the selected deployment's cookie name is accepted.

Browser JavaScript must not construct, read, or persist session IDs. Use the
browser cookie automatically with same-origin requests. Never put passwords or
session IDs in URLs, HTML, localStorage, sessionStorage, IndexedDB, or logs.
`/auth/me` returns only `{"account":{"id":"userA","username":"alice"}}`.

## CSRF tokens and Origin checks

CSRF protection stops another website from using cookies that the browser sends
automatically. SameSite cookies help, but every POST, PUT, and DELETE in the
REST API must also pass both Origin and CSRF checks. This includes registration
and login before the user has a session. No account or library mutation uses GET.

Use a server-side synchronizer-token mechanism:

1. Call `GET /api/v1/auth/csrf`. Check the request origin before issuing a token.
   If `Origin` is present, it must equal the configured origin exactly. Reject
   missing Origin on non-browser clients unless they send the configured value.
   A same-origin browser GET can omit Origin: in that case require an exact-origin
   `Referer` and `Sec-Fetch-Site: same-origin`. Reject `Origin: null`, foreign
   origins, and requests without either accepted proof with `403 csrf_failed`.
   The studio must keep its same-origin Referer available for this bootstrap.
2. Without a valid login session, set a separate random anonymous context cookie:
   `__Host-lambda_csrf_context` over HTTPS or `lambda_csrf_context` on loopback
   HTTP. Use the same HttpOnly, SameSite, Path, Secure, and Domain rules as the
   session cookie, with `Max-Age=900`. Store only a verifier of its random value.
   It grants no access to account or library data.
3. Generate a separate random 32-byte CSRF token. Store its verifier, expiry,
   and anonymous-context or session association on the server. Return the token
   in JSON as `{"csrf_token":"<token>","expires_in":900}`. A token is 43
   unpadded base64url characters from `A-Z`, `a-z`, `0-9`, `_`, and `-`.
   It expires after 15 minutes or when its context ends, whichever happens first.
4. Browser code keeps that CSRF token in memory and sends exactly
   `X-CSRF-Token: <token>` on unsafe requests. Use the bare token, with no prefix,
   quotes, spaces, or duplicate header. Compare verifiers in constant time.
   Missing cookies, a mismatched token, or an expired context fails with `403`.
5. On login and password change, invalidate the old CSRF context, generate a fresh
   token bound to the rotated session, and return it in `LoginResponse`.
   Clear the anonymous cookie on login. Old-context tokens must fail.
6. With a valid session, calling bootstrap refreshes that session's CSRF token
   without rotating or extending its absolute session lifetime. Refresh invalidates
   the previous token. Other tabs must refresh after a CSRF failure. Without a
   valid session, bootstrap only creates an anonymous context; it does not restore
   login. After logout, bootstrap again before the next login.

All unsafe REST requests require `Origin` to equal the configured application
origin, including scheme and port. No Referer fallback is allowed for unsafe
methods. A missing Origin fails. Origin matching does not use suffixes or wildcards.
Protected requests with no valid session return `401` before CSRF checks; requests
with a valid session but failed CSRF or Origin checks return `403`. Pre-auth
registration and login with failed checks also return `403`.

Tokens intentionally appear only in bootstrap, login, and successful password-change
responses, and in the request header. They must not appear in `/auth/me`, library
responses, error bodies, URLs, or logs. A CSRF token is not a login credential and
cannot be used without its matching cookie context.

The default deployment needs no CORS headers because the studio shares its
origin with the API. Cross-origin studio support is outside this contract's
deployment. Do not add wildcard origins or silently enable credentialed CORS.
`/rpc` has no account or library mutation and does not require these tokens;
its execution rules are separate in [Assig07/RPC.md](Assig07/RPC.md).

## Ownership, limits, and error order

Programs and collections have one immutable account ID stored in the database.
Cases belong through their parent collection. Every query and mutation uses the
account ID resolved from the server-validated session. Never accept an owner ID
or identity from a body, query, path, or browser state. Unknown fields, including
`owner_id` and `user_id`, return `400`.

All lists, uniqueness checks, revision checks, and snapshots are private to the
account. Different users can use the same program or collection name. Live-record
capacity is 1,000 per account; snapshot capacity is 100 per account. Each collection
can hold 100 cases. One account cannot consume another account's allocation.

A well-formed ID for someone else's record gets exactly the same `404` body as
an unknown ID. Do not return that record's revision or ETag. For nested cases,
check the owned parent and then the case under it. Cross-account cursor replay
gets the same `400 invalid_request` / `Invalid cursor.` as an unknown cursor.
Cursors are bound to the immutable account ID, list type, page size, and snapshot.
They remain usable after signing in again to the same account, but expire on
process restart. They never grant access without a valid session.

Apply these checks before disclosing record state: request-size limit; session
on protected routes; Origin and CSRF on unsafe routes; then media type and input
validation. For a well-formed target ID, check owned target existence before
`If-Match`. Only an existing owned target can produce `428` or a revision conflict.
Check account/network rate limits before expensive password hashing. Routing and
method errors use `404`/`405`; several invalid inputs need not report every error.

## Rate limits and safe errors

Use a client network key from the direct peer address. Do not trust forwarded
addresses unless a known proxy is explicitly configured. Use the normalized
username as the account-oriented key for registration/login, and the verified
account ID for password change. Apply the same controls to nonexistent usernames.

| Operation | Client/network limit | Account-oriented control |
| --- | --- | --- |
| Registration | 5 attempts per 10 minutes | 5 attempts per username per 10 minutes |
| Login | 20 attempts per minute | After 5 failed attempts in 60 seconds, delay further verification by 1 second; after 10, delay by 2 seconds |
| Password change | 10 attempts per minute | Same bounded failed-password delay as login |

Use fixed time windows for attempt limits; rejected requests do not extend the
window. Return `429 rate_limited` with `Retry-After` when a fixed-window limit is
hit. Failure delays expire after 60 seconds, never exceed 2 seconds, and must
still allow password verification. A successful verification clears its failure
counter. Account failures never create a hard login lockout; an attacker cannot
keep a victim account locked by repeatedly failing from another network.
Counters are bounded, expire, and reset at restart. These are local classroom
controls, not protection against distributed attacks or restart-based evasion.
The process also caps active sessions and anonymous CSRF contexts at 10,000
each, and each throttle map at 10,000 keys. Creating new entries at those bounds
returns temporary `429` responses; expired entries are removed first. CSRF
bootstrap can therefore also return `429`. These are global process memory
bounds; library record and snapshot limits remain per account.

All REST errors use the shared JSON envelope. Never return stack traces, database
paths, password verifiers, session records, raw cookies, or CSRF secrets in errors.
Disable sensitive request/response logging and redact credentials, Cookie,
Set-Cookie, and X-CSRF-Token in any diagnostics. A storage or verification error
must fail closed. The client must preserve unsaved edits after `401`, prompt for
sign-in, then obtain a fresh token. It must not silently retry a stale save.

## Durable storage and configuration

Use SQLite for accounts, password verifiers, programs, collections, ordered cases,
timestamps, revisions, and owner IDs. Store IDs separately from usernames. Use
parameterized queries, foreign keys on every connection, WAL journal mode, and
`synchronous=FULL`. Set up the initial schema in a transaction and track its
version with `PRAGMA user_version`; reject unsupported versions rather than
dropping or rebuilding data. Later schema upgrades must be explicit migrations.

Each mutation uses one transaction for ownership, current revision, uniqueness,
capacity, and all related changes. Return success only after commit. A failed or
interrupted transaction must leave the complete old state or complete new state,
never partial cases, order, or revisions. The same rule applies to deleting a
collection and its cases. No successful response may describe an uncommitted save.

Back up a running store with SQLite's backup API to a separate file, not by
copying only the live database while WAL is active. Before restore, validate the
backup's schema version, `PRAGMA integrity_check`, and `PRAGMA foreign_key_check`.
Stop the application before replacing live data and restart afterward. Keep a
copy of the current store until restore is validated. Accounts and saved records
survive restart; sessions, CSRF contexts, rate counters, and cursors are cleared.
No restore may revive a login session. Restricted backup access is required
because backups contain account names and password verifiers. Backups must not
contain deployment keys, environment files, or raw session IDs. See
[STORAGE.md](STORAGE.md) for the implemented schema, backup, restore, and
integrity-check commands, including recovery from interrupted restore.

The application holds an OS process lock for its database. Restore requires the
app to stop, validates a staged copy, archives the previous database and companions,
and replaces the live file. A pending-restore marker blocks startup after an
interruption until the operator completes restore. These are local administrator
commands; they are not HTTP routes. Restored password verifiers and library
records reflect the backup's time, while sessions and cursors are always discarded.

The backend reads the following environment variables. Relative database paths
are resolved from `MySolution/`. `BACKUP_DIR` is read by the maintenance CLI:

| Setting | Default or rule |
| --- | --- |
| `APP_ORIGIN` | `http://127.0.0.1:8001`; exact trusted origin |
| `DATABASE_PATH` | `data/library.sqlite3` relative to `MySolution/`; exclude database files from submission |
| `BACKUP_DIR` | `backups/` relative to `MySolution/`; separate from the live file and access-restricted |
| `SESSION_IDLE_SECONDS` | `1800` |
| `SESSION_ABSOLUTE_SECONDS` | `43200` |
| `CSRF_TTL_SECONDS` | `900` |
| `ARGON2_MEMORY_KIB` | `19456` minimum |
| `ARGON2_TIME_COST` | `2` minimum |
| `ARGON2_PARALLELISM` | `1` lane |

Cookie names and Secure behavior follow the configured deployment, rather than
a switch that can disable Secure on public HTTP. Reject non-loopback HTTP setup.
The initial application does not offer account deletion: account and library
records remain until their owner deletes supported library records or the local
administrator retires the store under a documented retention policy. Backup
copies remain until the administrator removes them. There is no email verification,
email reset, external recovery, MFA, social login, or identity proofing. This is
a classroom account system; do not describe it as production account recovery.

## Complete authentication and failure examples

Values in angle brackets are placeholders, not real passwords, credentials, or
tokens. The browser applies Set-Cookie itself; JavaScript never reads it. Below,
HTTP uses the loopback cookie names. HTTPS uses the `__Host-` names and Secure.

First obtain an anonymous CSRF context:

```http
GET /api/v1/auth/csrf HTTP/1.1
Host: 127.0.0.1:8001
Origin: http://127.0.0.1:8001

HTTP/1.1 200 OK
Content-Type: application/json
Cache-Control: no-store
Set-Cookie: lambda_csrf_context=<anonymous-context>; HttpOnly; SameSite=Lax; Path=/; Max-Age=900

{"csrf_token":"<anonymous-csrf-token>","expires_in":900}
```

Register, then sign in using that context. Registration does not consume it:

```http
POST /api/v1/auth/register HTTP/1.1
Host: 127.0.0.1:8001
Content-Type: application/json
Origin: http://127.0.0.1:8001
Cookie: lambda_csrf_context=<anonymous-context>
X-CSRF-Token: <anonymous-csrf-token>

{"username":"Alice","password":"<password-placeholder>"}

HTTP/1.1 200 OK
Content-Type: application/json
Cache-Control: no-store

{"message":"If this username can be registered, the account is ready. Try signing in or choose another username."}
```

```http
POST /api/v1/auth/login HTTP/1.1
Host: 127.0.0.1:8001
Content-Type: application/json
Origin: http://127.0.0.1:8001
Cookie: lambda_csrf_context=<anonymous-context>
X-CSRF-Token: <anonymous-csrf-token>

{"username":"alice","password":"<password-placeholder>"}

HTTP/1.1 200 OK
Content-Type: application/json
Cache-Control: no-store
Set-Cookie: lambda_session=<new-session>; HttpOnly; SameSite=Lax; Path=/; Max-Age=43200
Set-Cookie: lambda_csrf_context=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0

{"account":{"id":"userA","username":"alice"},"csrf_token":"<session-csrf-token>","expires_in":900}
```

An authenticated save uses the cookie automatically and the new CSRF token:

```http
POST /api/v1/programs HTTP/1.1
Host: 127.0.0.1:8001
Content-Type: application/json
Origin: http://127.0.0.1:8001
Cookie: lambda_session=<new-session>
X-CSRF-Token: <session-csrf-token>

{"name":"Answer","source":"40 + 2"}

HTTP/1.1 201 Created
Content-Type: application/json
Cache-Control: no-store
ETag: "1"
Location: /api/v1/programs/progA

{"program":{"id":"progA","name":"Answer","source":"40 + 2","description":"","created_at":"2026-12-11T20:00:00Z","updated_at":"2026-12-11T20:00:00Z","revision":1}}
```

Missing or expired session: `GET /api/v1/programs` without a valid cookie
returns `401` and no redirect:

```json
{"error":{"code":"authentication_required","message":"Sign in to continue."}}
```

Failed CSRF check: the save above with a valid session but a missing, old, or
wrong `X-CSRF-Token` returns `403`. An untrusted Origin returns the same body:

```json
{"error":{"code":"csrf_failed","message":"Request verification failed. Refresh your sign-in context and try again."}}
```

Cross-account lookup: a different signed-in account requests
`GET /api/v1/programs/progA`. It gets `404`, without an ETag, exactly as for a
nonexistent program:

```json
{"error":{"code":"record_not_found","message":"Program not found."}}
```

Stale revision: after `progA` reaches revision 2, its owner sends
`PUT /api/v1/programs/progA` with valid Origin, cookie, and CSRF token, but
`If-Match: "1"`. With valid program input, the response is `409`, `ETag: "2"`:

```json
{"error":{"code":"revision_conflict","message":"The program has changed. Reload it before saving.","current_revision":2}}
```

Password change uses the same Origin, cookie, and CSRF header with
`PUT /api/v1/auth/password` and this body:

```json
{"current_password":"<current-password-placeholder>","new_password":"<new-password-placeholder>"}
```

Success returns `200 LoginResponse` with a new cookie and token; old cookies
and tokens fail. Logout uses `POST /api/v1/auth/logout`, the current cookie,
Origin, and token, with no body; success returns `204` and expires the cookies.
`GET /api/v1/auth/me` with a valid cookie returns `200 AccountResponse`:

```json
{"account":{"id":"userA","username":"alice"}}
```

The remaining sections preserve the Assignment 09 library shapes, validation,
revision behavior, and examples, with ownership and durable storage added.

## Transport and JSON schemas

The local REST base URL is `http://127.0.0.1:8001/api/v1`.
The studio and the public `/rpc` route use the same origin. The application
forwards `/rpc` to the separate Assign07 execution service. See
[the RPC contract](Assig07/RPC.md) for its methods, schemas, errors, limits,
and examples. The library service never executes LAMBDA source.

Requests with a body must use `Content-Type: application/json`, optionally
with `charset=utf-8`. Other media types or charsets return `415`.
Bodies must be UTF-8 JSON objects. Malformed JSON, duplicate object keys,
non-finite numbers, and unknown fields return `400`. JSON `null` does not
replace a required string or an omitted description.

Every response with a body uses `Content-Type: application/json`.
Successful program and collection deletes return `204` with no body or
JSON content type. Other successful operations return JSON as shown below.
Responses use `Cache-Control: no-store` so clients fetch current data.
GET and DELETE requests have no body; a nonempty body returns `400`.

[openapi.yaml](openapi.yaml) uses OpenAPI 3.1 and its JSON Schema dialect.
The route tables name entries under `components.schemas`. For example,
`ProgramInput` means `openapi.yaml#/components/schemas/ProgramInput`. All error bodies use
`ErrorResponse`. A dash means no body, so no body schema applies.
Enable `date-time` format checking when validating timestamps.

Schemas describe JSON structure. The service also checks UTF-8 byte counts,
name uniqueness, headers, cursors, and state changes. Schema `default` values
document defaults; the service must actually apply them.

## Library and health routes

Paths below are relative to `/api/v1`. `id` and `case_id` are IDs returned
by the service. `If-Match` is required where shown. Case operations use the
parent collection's revision. Every library route requires a valid session.
Every POST, PUT, and DELETE also requires `Origin` and `X-CSRF-Token`.
Health is public and does not require a session or CSRF token.

| Method | Path | Request schema | Required header | Success | Response schema |
| --- | --- | --- | --- | --- | --- |
| GET | `/health` | - | - | 200 | `HealthResponse` |
| POST | `/programs` | `ProgramInput` | - | 201 | `ProgramResponse` |
| GET | `/programs` | - | - | 200 | `ProgramListResponse` |
| GET | `/programs/{id}` | - | - | 200 | `ProgramResponse` |
| PUT | `/programs/{id}` | `ProgramInput` | `If-Match` | 200 | `ProgramResponse` |
| DELETE | `/programs/{id}` | - | `If-Match` | 204 | - |
| POST | `/collections` | `CollectionInput` | - | 201 | `CollectionResponse` |
| GET | `/collections` | - | - | 200 | `CollectionListResponse` |
| GET | `/collections/{id}` | - | - | 200 | `CollectionResponse` |
| PUT | `/collections/{id}` | `CollectionInput` | `If-Match` | 200 | `CollectionResponse` |
| DELETE | `/collections/{id}` | - | `If-Match` | 204 | - |
| POST | `/collections/{id}/cases` | `CaseInput` | `If-Match` | 201 | `CollectionResponse` |
| PUT | `/collections/{id}/cases/{case_id}` | `CaseInput` | `If-Match` | 200 | `CollectionResponse` |
| DELETE | `/collections/{id}/cases/{case_id}` | - | `If-Match` | 200 | `CollectionResponse` |

Single-record reads and all successful writes that return a record include
its current `ETag`. Case writes return the collection's `ETag`, including
case deletion. Program and collection creation also return `Location` with
the new resource path. List and health responses have no `ETag`.
Deleting a whole record has no new revision and returns no `ETag`.

Only the methods above are supported. Other methods on a known path return
`405` and an `Allow` header listing its supported methods. Unknown paths
return `404`. Paths have no trailing slash; an extra slash returns `404`.
HEAD is also unsupported. As required by HTTP, its response has no body,
including when its status is an error.

## Fields and rules

| Record | Fields always returned |
| --- | --- |
| Program | `id`, `name`, `source`, `description`, `created_at`, `updated_at`, `revision` |
| Collection | `id`, `name`, `description`, `created_at`, `updated_at`, `revision`, `cases` |
| Case | `id`, `name`, `source`, `expected`, `description` |

IDs are opaque strings generated by the service. They contain 1 to 128 ASCII
letters, digits, underscores, or hyphens. Clients copy IDs; they do not make
them up. A case ID is unique within its collection. Malformed path IDs return
`400`; well-formed IDs with no matching record return `404`.

Names must be strings with at least one non-whitespace character. The service
trims leading and trailing whitespace and stores the trimmed name. Comparison
is case-sensitive, with no other normalization: `Demo` and `demo` differ.
Program names must be unique among the signed-in account's programs.
Collection names must be unique among that account's collections. Case names must be unique within their own collection.
An update may keep its own name. A name used by a different record in the
same scope returns `409 duplicate_name`.

Source is a nonempty string stored exactly as sent, including whitespace.
The database does not check whether it is a valid LAMBDA expression.
Descriptions are optional strings in requests and default to `""`.
They are always present in responses. PUT replaces the writable fields:
omitting a description on PUT resets it to `""`.
Collection PUT changes only its name and description; it cannot replace cases.

Creation sets both timestamps to the same UTC time, such as
`2026-11-30T20:00:00.000000Z`. Updates keep `created_at` and refresh
`updated_at`. Timestamps are not revision tokens; fast updates may share a
timestamp. Programs and collections have revisions; cases use the parent
collection's revision and have no separate timestamps or revision.
Clients must not send IDs, timestamps, revisions, cases on collection PUT,
or any other unknown fields.

Adding a case appends it. Updating a case keeps its ID and position.
Deleting a case preserves the order of the remaining cases.
Each case holds its own source snapshot with no link to a program.
Deleting or editing a program leaves all saved cases unchanged.
Deleting a collection removes all its live cases. Old pagination snapshots
may still contain the captured collection and cases until the process stops. Snapshots are private to their owning account.

## Expected outcomes

The `expected` object must be exactly one of these shapes:

```json
{"kind": "value", "value": "720"}
```

```json
{"kind": "error", "category": "syntax"}
```

```json
{"kind": "error", "category": "type"}
```

No extra fields are allowed inside `expected`. A value is a string, even
when it represents a number; an empty formatted value is allowed.
The database stores the expectation without judging its correctness.

When running a collection, the studio matches a value only if LAMBDA3
succeeds and returns exactly the saved formatted string. It maps LAMBDA3's
`syntax` error category to `syntax`, and its `typecheck` category to `type`.
Timeouts, network failures, runtime errors, and unexpected server failures
do not match either expected error. Each case gets a result, even if an
earlier case fails. The client keeps the case ID and source snapshot used
for each run so edits during a run cannot label an old result as a new one.

## Limits

| Item | Limit | Error when exceeded |
| --- | --- | --- |
| HTTP request body | 262,144 bytes | `413 request_too_large` |
| Name before trimming | 200 Unicode characters | `400 invalid_request` |
| Source | 65,536 UTF-8 bytes | `400 invalid_request` |
| Description | 2,000 Unicode characters | `400 invalid_request` |
| Expected value | 65,536 Unicode characters | `400 invalid_request` |
| Page size | Default 50; minimum 1; maximum 100 | `400 invalid_request` |
| Cases in one collection | 100 | `409 capacity_limit` |
| Total live records per account | 1,000, counting programs, collections, and cases together | `409 capacity_limit` |
| Retained multi-page list snapshots per account | 100 | `409 capacity_limit` |

Limits are inclusive. Field errors name the affected field and its limit.
A body over the byte limit gets `413` even if it would also contain an
oversized field. Deletion frees live-record capacity. Reading stored data
does not count as creating live records.

## Lists and snapshot cursors

Both list routes accept only `limit` and `cursor`, each at most once.
Other routes accept no query parameters. Unknown, repeated, or empty query
parameters return `400 invalid_request`. A limit must contain decimal digits
and have a value from 1 through 100; signs and fractional numbers are invalid.

Without a cursor, a list request captures complete copies of only the signed-in account's records of
that kind in a consistent database read transaction. It sorts them by `(created_at, id)`
in ascending order and returns the first page. Collection copies include
their ordered cases. No matches produces `{"items": [], "next_cursor": null}`.
The last page always has `next_cursor: null`.

If more pages exist, the service keeps the copied list and page size in
memory, bound to the immutable account ID and list kind. It generates random URL-safe cursor tokens and maps each token to
that snapshot and the next page offset. Tokens have 1 to 128 characters
from the same alphabet as IDs, but have no client-visible meaning.
The next request sends the returned token, for example
`GET /programs?cursor=pageTokenA`. It may omit `limit` or repeat the original
limit. Changing the page size returns `400`.

All later pages use the captured copies, even if a record is changed or
deleted. New records are excluded. Reusing a cursor returns the same page
and the same next cursor. A cursor from the wrong list route, an unknown
token, a malformed token, or a token from a stopped process, or a token owned by another account returns
`400 invalid_request` with the same message: `Invalid cursor.`

Snapshots and their tokens last until the service stops. They are not
evicted when the last page is read, since callers may repeat a request.
The service allows at most 100 retained multi-page snapshots per account; an attempt
to start another returns `409 capacity_limit`. Existing cursor chains still
work. A list that fits on one page needs no retained snapshot and still
works at this limit. Snapshot data is separate from the 1,000 live-record
limit. These bounds keep both live data and retained copies finite.

## Revisions and atomic changes

A new program or collection starts at revision `1`.
Its strong entity tag is the quoted decimal revision: `ETag: "1"`.
To change or delete it, send that exact value: `If-Match: "1"`.
Weak tags, unquoted numbers, `*`, lists of tags, leading zeroes, and other
formats return `400 invalid_request`.

For a well-formed target ID, the service checks whether the target exists
before checking `If-Match`. For case updates and deletes it checks both
the parent and case. A missing target returns `404` even when the header
is missing or stale. For an existing target, a missing header returns
`428 precondition_required`; a well-formed stale tag returns
`409 revision_conflict` with `current_revision`. Conflicts also include the
current `ETag`, allowing the client to report the conflict and reload.
The client must not retry an old edit with a newer tag without user review.

Every successful PUT increments the record's revision by exactly one, even
if its writable values are unchanged. Every successful case add, update,
or delete increments the collection revision once and refreshes its update
time. Deleting a whole program or collection checks its current revision
but does not create another revision.

Use one server process and database transactions around state checks and changes.
The lookup, revision check, validation, uniqueness/capacity checks, and
complete change must succeed together. Failed operations leave records,
case order, timestamps, and revisions unchanged. Two updates using the same
revision cannot both succeed: one succeeds and the other gets `409`.
Reads and snapshot capture use consistent read transactions and return copies,
so callers cannot see a partly completed change. The deployment target is one
application process. Only cursors, sessions, and CSRF contexts are kept in memory;
accounts and library records are stored in SQLite.

## Status and error bodies

| Status | Error code, when applicable | Meaning |
| --- | --- | --- |
| 200 | - | Successful read, update, or case deletion |
| 201 | - | Program, collection, or case created |
| 204 | - | Program or collection deleted; no body |
| 400 | `invalid_request` | Invalid JSON, field, path parameter, query, or header |
| 400 | `password_rejected` | Password does not meet the documented length or blocklist policy |
| 401 | `authentication_required` | Missing, invalid, expired, or revoked session |
| 401 | `invalid_credentials` | Generic sign-in or current-password failure |
| 403 | `csrf_failed` | CSRF token or Origin check failed |
| 404 | `record_not_found` | Missing record, case, or route; includes records owned by another account |
| 405 | `method_not_allowed` | Unsupported method on a known route |
| 409 | `duplicate_name` | Name already used in the same scope |
| 409 | `revision_conflict` | Stale revision; includes current revision |
| 409 | `capacity_limit` | Too many records, cases, or retained snapshots |
| 413 | `request_too_large` | HTTP body exceeds the byte limit |
| 415 | `unsupported_media_type` | Body is not declared as UTF-8 JSON |
| 428 | `precondition_required` | Existing target needs an `If-Match` header |
| 429 | `rate_limited` | Temporary throttle; `Retry-After` gives whole seconds to wait |
| 500 | `internal_error` | Unexpected service failure |

Every error uses the same envelope, including routing and framework errors:

```json
{"error": {"code": "invalid_request", "message": "limit must be an integer from 1 to 100."}}
```

Only a revision conflict includes `current_revision`. Clients branch on
`code`, not the human-readable message. Unexpected failures use a general
message such as `An unexpected server error occurred.`; they never expose
tracebacks or internal paths. Other than the missing-record precedence
above, callers should fix one reported problem at a time when a request
has several errors.

## Request and response examples

These retained library examples show paths from the base URL. Each library
request assumes a valid session cookie. Each POST, PUT, and DELETE also sends
the current `X-CSRF-Token` and exact application `Origin`, even when those
headers are omitted below to keep the examples short. The complete header
example in the authentication section shows their format. Each HTTP response with JSON has
`Content-Type: application/json`; each request with JSON has that header too.
Example IDs, timestamps, and tokens stand for values generated by the server.

### Health

`GET /health` returns `200`:

```json
{"status": "ok", "version": "1.0"}
```

### Create a program

`POST /programs`:

```json
{"name": "  Answer  ", "source": "40 + 2"}
```

Response: `201`, `ETag: "1"`, `Location: /api/v1/programs/progA`:

```json
{"program": {"id": "progA", "name": "Answer", "source": "40 + 2", "description": "", "created_at": "2026-11-30T20:00:00Z", "updated_at": "2026-11-30T20:00:00Z", "revision": 1}}
```

### List and get programs

`GET /programs?limit=1` returns `200`. Suppose only that program exists:

```json
{"items": [{"id": "progA", "name": "Answer", "source": "40 + 2", "description": "", "created_at": "2026-11-30T20:00:00Z", "updated_at": "2026-11-30T20:00:00Z", "revision": 1}], "next_cursor": null}
```

If another program existed in the snapshot, `next_cursor` would instead
be a string such as `pageTokenA`. Request the next page with
`GET /programs?cursor=pageTokenA`.

`GET /programs/progA` returns `200`, `ETag: "1"`, and the same complete
`{"program": ...}` body shown in the create response above.

### Update a program

`PUT /programs/progA` with `If-Match: "1"`:

```json
{"name": "Answer", "source": "41 + 1", "description": "Updated example"}
```

Response: `200`, `ETag: "2"`:

```json
{"program": {"id": "progA", "name": "Answer", "source": "41 + 1", "description": "Updated example", "created_at": "2026-11-30T20:00:00Z", "updated_at": "2026-11-30T20:01:00Z", "revision": 2}}
```

### Stale revision, invalid input, and delete

Repeating that PUT with `If-Match: "1"` returns `409`, `ETag: "2"`:

```json
{"error": {"code": "revision_conflict", "message": "The program has changed. Reload it before saving.", "current_revision": 2}}
```

`GET /programs?limit=0` returns `400`:

```json
{"error": {"code": "invalid_request", "message": "limit must be an integer from 1 to 100."}}
```

`DELETE /programs/progA` with `If-Match: "2"` returns `204` with no body.
A later `GET /programs/progA` returns `404`:

```json
{"error": {"code": "record_not_found", "message": "Program not found."}}
```

### Create and read a collection

`POST /collections`:

```json
{"name": "Examples", "description": "Basic checks"}
```

Response: `201`, `ETag: "1"`, `Location: /api/v1/collections/colA`:

```json
{"collection": {"id": "colA", "name": "Examples", "description": "Basic checks", "created_at": "2026-11-30T20:02:00Z", "updated_at": "2026-11-30T20:02:00Z", "revision": 1, "cases": []}}
```

`GET /collections/colA` returns `200`, `ETag: "1"`, and that same full body.
`GET /collections?limit=50` returns `200`:

```json
{"items": [{"id": "colA", "name": "Examples", "description": "Basic checks", "created_at": "2026-11-30T20:02:00Z", "updated_at": "2026-11-30T20:02:00Z", "revision": 1, "cases": []}], "next_cursor": null}
```

### Add a case

`POST /collections/colA/cases` with `If-Match: "1"`:

```json
{"name": "Answer case", "source": "40 + 2", "expected": {"kind": "value", "value": "42"}}
```

Response: `201`, `ETag: "2"`:

```json
{"collection": {"id": "colA", "name": "Examples", "description": "Basic checks", "created_at": "2026-11-30T20:02:00Z", "updated_at": "2026-11-30T20:03:00Z", "revision": 2, "cases": [{"id": "caseA", "name": "Answer case", "source": "40 + 2", "expected": {"kind": "value", "value": "42"}, "description": ""}]}}
```

### Update collection metadata

`PUT /collections/colA` with `If-Match: "2"`:

```json
{"name": "Saved examples", "description": "Checks for the demo"}
```

Response: `200`, `ETag: "3"`. The case and its position are unchanged:

```json
{"collection": {"id": "colA", "name": "Saved examples", "description": "Checks for the demo", "created_at": "2026-11-30T20:02:00Z", "updated_at": "2026-11-30T20:04:00Z", "revision": 3, "cases": [{"id": "caseA", "name": "Answer case", "source": "40 + 2", "expected": {"kind": "value", "value": "42"}, "description": ""}]}}
```

### Update a case

`PUT /collections/colA/cases/caseA` with `If-Match: "3"`:

```json
{"name": "Answer case", "source": "41 + 1", "expected": {"kind": "value", "value": "42"}, "description": "Same answer"}
```

Response: `200`, `ETag: "4"`:

```json
{"collection": {"id": "colA", "name": "Saved examples", "description": "Checks for the demo", "created_at": "2026-11-30T20:02:00Z", "updated_at": "2026-11-30T20:05:00Z", "revision": 4, "cases": [{"id": "caseA", "name": "Answer case", "source": "41 + 1", "expected": {"kind": "value", "value": "42"}, "description": "Same answer"}]}}
```

### Delete a case and collection

`DELETE /collections/colA/cases/caseA` with `If-Match: "4"` returns
`200`, `ETag: "5"`:

```json
{"collection": {"id": "colA", "name": "Saved examples", "description": "Checks for the demo", "created_at": "2026-11-30T20:02:00Z", "updated_at": "2026-11-30T20:06:00Z", "revision": 5, "cases": []}}
```

`DELETE /collections/colA` with `If-Match: "5"` returns `204` with no body.
Deleting a collection with cases would remove those cases too.
