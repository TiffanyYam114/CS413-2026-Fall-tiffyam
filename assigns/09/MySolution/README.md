# Assignment 9 database service

This folder contains the in-memory REST database service, a browser studio
with a storage adapter, and the LAMBDA3 execution service.

**Stopping the database service clears all saved data and pagination cursors.**
Reloading a browser or reconnecting a client does not clear data while the
same service process is running. The database has no disk persistence.

## Setup

Use Python 3.12 or later. Dependencies are Flask 3.1.3 and jsonschema 4.26.0.
The full test suite also needs Node.js 22+ and Chrome or Edge. These are
test tools only; they are not needed to use the studio in a browser.
The verified environment used Python 3.15.2 and Node.js 26.13.0 on Windows.
Run these PowerShell commands from `assigns/09`:

```powershell
python -m pip install -r MySolution/requirements.txt
```


## Local addresses

| Component | Address | Purpose |
| --- | --- | --- |
| Browser studio | `http://127.0.0.1:8002/` | Open this page to use the application |
| Database API | `http://127.0.0.1:8001/api/v1` | Store programs, collections, and cases |
| Database health | `http://127.0.0.1:8001/api/v1/health` | Check that the database is responding |
| LAMBDA3 API | `http://127.0.0.1:8000/rpc` | Execute source using JSON-RPC over HTTP POST |

## Start the database

From `assigns/09`:

```powershell
python -B -m MySolution.database_app
```

The base URL is `http://127.0.0.1:8001/api/v1`.
Keep this terminal open. Ctrl+C stops the service and clears its data.
Use one process; multiple independent server workers would have separate
stores. The server accepts concurrent requests using threads and a shared
lock. It is intended for local, single-user use.

The database does not need the execution service running. To run the copied
LAMBDA3 service separately, open another terminal in `assigns/09` and run:

```powershell
python -B -m MySolution.app
```

That service receives JSON-RPC requests at `http://127.0.0.1:8000/rpc`.
The database never imports it or executes source code.

## Start the browser studio

Leave the database and LAMBDA3 servers running. In a third terminal, from
`assigns/09`, run:

```powershell
python -B -m MySolution.studio_server
```

Open **http://127.0.0.1:8002/** in a browser. There is no frontend build or
Node.js dependency for using the studio. Do not open `index.html` directly.
The studio server serves the page and forwards its HTTP requests to the
two services. All browser requests use the same origin, so no CORS setup
is needed. It does not execute code or hold saved records itself.

### Programs and conflicts

Enter a program name and source, then click **Save program**. Reload the
browser, choose it from **Saved programs**, and click **Open**. Edit the
source and save again. **Unsaved edits** appears whenever the editor
differs from its saved copy. Leaving an edited record or reloading its
server copy asks before discarding edits.

To try a conflict, open the same saved program in two browser tabs. Save a
change in the first tab, then save a different edit in the second. The
second tab shows a conflict and keeps its edits. **Reload server copy**
loads the newer version after you agree to discard the unfinished edits.
The client never retries a stale save with a newer revision automatically.
The same checks apply to collection metadata and case changes.

### Collections and results

1. Name a collection and click **Save collection**.
2. Enter a case named `Answer`, source `40 + 2`, outcome **Formatted value**,
   and exact value `42`. Click **Add case**.
3. Click **New case**. Name it `Syntax`, enter source `(`, and choose
   **Syntax error**. Click **Add case**.
4. Click **Reload server copy** to verify the saved cases are retrieved.
5. Click **Run saved cases**. Both cases should show **PASS** through the
   real LAMBDA3 service. **View snapshot** shows the source, case ID,
   collection name, and revision used for each result.
6. To see a failure, add a case with source `1` and expected value `999`.
   Other cases still run. A type-error example is `1 + true` with expected
   outcome **Type error**.

Choose a case and click **Edit selected case** to edit it. Saving keeps
its ID and position. **Delete case** removes it. **Use program source**
copies the current program source into the case editor; saving the case
stores an independent snapshot.

Runs fetch the saved collection and ignore unsaved drafts. Editing during
a run is allowed; results stay tied to the captured IDs, sources, and
expectations. Timeouts, unavailable services, and unexpected errors show
failed cases and cannot pass as expected syntax/type errors.

## Try the database directly

In another PowerShell terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8001/api/v1/health

$programBody = @{ name = 'Answer'; source = '40 + 2' } | ConvertTo-Json
$saved = Invoke-RestMethod http://127.0.0.1:8001/api/v1/programs -Method Post -ContentType 'application/json' -Body $programBody
$programUrl = 'http://127.0.0.1:8001/api/v1/programs/' + $saved.program.id
Invoke-RestMethod $programUrl

$editedBody = @{ name = 'Answer'; source = '41 + 1' } | ConvertTo-Json
Invoke-RestMethod $programUrl -Method Put -ContentType 'application/json' -Headers @{ 'If-Match' = '"1"' } -Body $editedBody
Invoke-RestMethod $programUrl -Method Delete -Headers @{ 'If-Match' = '"2"' }
```

Creation starts at revision 1; the successful update returns revision 2.
Real clients should copy `ETag` from the latest read or write into
`If-Match`. An old revision returns `409` without changing the record.

See `API.md` for every route, header, error, and request/response
example. `api.schema.json` defines the JSON body formats.

## Limits

| Item | Limit |
| --- | --- |
| HTTP request body | 262,144 bytes |
| Name before trimming | 200 characters |
| Source | 65,536 UTF-8 bytes |
| Description | 2,000 characters |
| Expected formatted value | 65,536 characters |
| Page size | 1 to 100; default 50 |
| Cases per collection | 100 |
| Total live programs, collections, and cases | 1,000 |
| Retained multi-page snapshots | 100 until restart |

## Code structure

| File | Responsibility |
| --- | --- |
| `database_app.py` | HTTP routes, headers, status codes, and JSON errors |
| `database_validation.py` | JSON parsing, schema validation, parameters, and revision headers |
| `database_service.py` | CRUD rules, uniqueness, limits, revisions, and pagination snapshots |
| `database_store.py` | Replaceable `Store` interface, lock, and in-memory backend |
| `database_errors.py` | Shared errors without a Flask dependency |
| `studio_server.py` | Serves the browser client and forwards HTTP to fixed local service addresses |
| `web/storage-adapter.mjs` | All browser REST routes, JSON bodies, pagination, and revision headers |
| `web/execution-client.mjs` | LAMBDA3 JSON-RPC calls, outcome comparison, and snapshot-based collection runs |
| `web/editor-state.mjs` | Saved records, unsaved drafts, and revision state independent of the UI |
| `web/transport.mjs` | Network timeouts and consistent client errors |
| `web/app.mjs`, `web/index.html`, `web/styles.css` | Studio interactions, accessible forms, and responsive layout |
| `app.py`, `dispatcher.py`, `lambda_service.py`, `rpc_errors.py` | Copied Assign07 execution service |

The service makes each change under the store's transaction lock. It first
works on a copy, checks every rule, and then saves the complete result.
Lists capture their own copies and retain them for the cursor chain.

The following diagram shows the two separate request paths. Source is
executed only through the execution client and LAMBDA3 service.

```mermaid
flowchart LR
    UI[Browser studio] --> Adapter[Storage adapter]
    Adapter --> Proxy[Studio server :8002]
    Proxy --> REST[Database REST API :8001]
    REST --> Store[In-memory store]
    UI --> Execution[Execution client]
    Execution --> Proxy
    Proxy --> Lambda[LAMBDA3 service :8000]
```

## Tests

From `assigns/09`:

```powershell
python -B -m unittest discover -s MySolution/tests -t . -v
```

The completed Task 4 run passed **47 Python tests**, including a wrapper
that ran **16 JavaScript checks** and a headless browser workflow. No tests
were skipped in that run. A successful run on another machine should also
report no skips when verifying the whole assignment.

To run just the database tests:

```powershell
python -B -m unittest MySolution.tests.test_database -v
```

To run just the studio, integration, and submission checks:

```powershell
python -B -m unittest MySolution.tests.test_studio -v
```

No manually running server is needed. The database tests use Flask's test
client. Studio tests start temporary local servers and exercise the actual
JavaScript adapter and real LAMBDA3 execution. These additional tests need
Node.js 22+ (tested with 26.13.0). They are skipped if Node.js is missing.

The browser check also needs Chrome or Edge. It runs headlessly using
Node's built-in WebSocket; no browser automation package is needed. Set
`STUDIO_BROWSER` to the browser executable if it is not in a detected
location. The browser check is skipped when no browser is found. A
restricted sandbox may require permission to launch browser processes.

Run the JavaScript unit tests alone with:

```powershell
node --test MySolution/tests/studio.test.mjs
```

The three live-service tests are skipped in this standalone command; the
Python test runner supplies their servers. See `TESTING.md`
for coverage and observed results.