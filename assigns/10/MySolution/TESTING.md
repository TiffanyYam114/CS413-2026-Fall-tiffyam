# Testing

Tasks 1–4 provide the contract, backend, storage tooling and integrated studio.
Backend tests use Flask's HTTP test client, real Argon2id and temporary SQLite
files. Studio integration tests also start a real loopback HTTP server, call
real LAMBDA3 and drive a real headless browser. No database or working account
credential is submitted.

## Backend checks

Use Python 3.12 or later with `MySolution/requirements.txt` installed. From
`assigns/10/`, run:

```text
python -B -m unittest discover -s MySolution/tests -t . -v
python -B -m MySolution.tools.benchmark_passwords
```

`tests/test_auth.py` contains the checks below. The suite was run on December 11,
2026. All 48 tests passed. Each `test_...` name below is a method in `AuthTests`.

| Requirement | Representative test names | What the result shows |
| --- | --- | --- |
| Registration and generic duplicate replies | `test_registration_normalization_duplicate_and_no_auto_login`, `test_username_rules` | Usernames are normalized; duplicate registration neither exposes availability nor changes the password |
| Password length and Unicode | `test_password_length_unicode_spaces_and_nfc`, `test_password_minimum_and_no_composition_rules`, `test_password_whitespace_is_preserved` | NFC, the 15/256 boundaries, spaces, and Unicode work without character-category rules |
| Blocklist and bounded input | `test_every_blocklisted_and_context_password_is_rejected`, `test_registration_oversized_password_is_not_hashed`, `test_login_oversized_or_empty_password_is_not_hashed` | Listed passwords are rejected; oversized input never reaches hashing |
| Password hashing and upgrades | `test_hash_parameters_salts_and_upgrade`, `test_hash_upgrade_keeps_stronger_existing_parameters` | Real salted Argon2id hashes meet the policy and old work factors can be upgraded |
| Generic login and failed verification | `test_wrong_unknown_disabled_and_malformed_hash_have_equivalent_login_errors` | Wrong credentials, unknown/disabled users, and damaged hashes do not disclose account status |
| HTTP input validation | `test_unknown_fields_and_wrong_types_rejected`, `test_safe_reads_do_not_change_library_and_protocol_errors_stay_json` | Invalid input gets JSON errors; library reads leave saved records unchanged |
| Cookie and session storage rules | `test_cookie_flags_and_session_only_stores_verifiers`, `test_https_cookie_host_prefix_and_secure` | Local/HTTPS cookies have the expected flags; raw session IDs and CSRF tokens are not stored in session records |
| Transport configuration | `test_nonloopback_http_and_bad_settings_fail_at_startup`, `test_host_and_forwarded_headers_cannot_change_cookie_policy` | Public HTTP is refused; caller-supplied proxy headers cannot select cookie security |
| Session rotation and fixation defense | `test_sign_in_rotates_session_and_invalidates_previous_context`, `test_anonymous_context_cannot_be_replayed_after_login` | Old sessions and anonymous CSRF contexts cannot be reused after login |
| Server-side expiry | `test_idle_expiry`, `test_activity_extends_idle_but_not_absolute_lifetime` | Activity extends idle lifetime but cannot extend the absolute deadline |
| Invalid and revoked sessions | `test_missing_malformed_unknown_and_duplicate_session_cookie`, `test_logout_revokes_replayed_cookie_and_clears_cookie`, `test_disabling_account_invalidates_an_existing_session` | Invalid cookies fail and revoked sessions stay revoked |
| Password change | `test_password_change_rotates_and_revokes_all_old_sessions`, `test_password_change_checks_current_password_and_new_policy`, `test_concurrent_password_changes_cannot_keep_an_old_session` | Current password is checked; successful changes rotate the session and revoke old sessions even with concurrent requests |
| Every protected route | `test_every_library_route_and_auth_account_route_requires_a_session` | All 13 library operations and all three protected auth operations reject anonymous requests |
| CSRF and Origin on every unsafe route | `test_every_unsafe_route_requires_csrf_and_origin`, `test_preauth_registration_and_login_require_both_checks` | The 13 unsafe REST operations reject missing tokens and missing/untrusted Origins |
| Bootstrap and token lifecycle | `test_bootstrap_origin_and_browser_fallback`, `test_csrf_expiry_refresh_and_context_binding`, `test_anonymous_context_expiry_and_invalid_token_formats` | Bootstrap verifies origin; tokens expire, refresh, and remain tied to their cookie context |
| Account isolation | `test_two_accounts_cannot_read_modify_delete_or_infer_each_others_records`, `test_owner_id_body_query_and_headers_cannot_select_identity` | Lists and nested cases stay private; browser-supplied identity is rejected or ignored |
| Cursor isolation | `test_cursor_snapshots_are_private_stable_and_survive_same_account_relogin` | Another account cannot replay cursors; captured pages stay stable and belong to the original account |
| Retained library rules | `test_revisions_case_order_and_atomic_failures_remain_correct`, `test_capacity_and_snapshot_limits_are_per_account`, `test_concurrent_same_revision_only_one_write_succeeds` | Revisions, case order, account limits, snapshots, and stale-write rejection still work |
| Rate limits | `test_network_throttle_retry_after_and_fixed_window_recovery`, `test_account_delay_is_bounded_and_does_not_lock_out_valid_password`, `test_registration_account_limit_and_password_change_network_limit`, `test_registration_network_limit_applies_across_different_names` | Network/account limits are enforced; windows expire and bounded account delays allow a valid login |
| Bounded session/CSRF memory | `test_session_and_anonymous_context_capacity_are_bounded` | New entries at capacity get a temporary error; expired contexts free space |
| Restart behavior | `test_restart_keeps_account_and_records_but_rejects_old_session_and_cursor` | Accounts and saved programs survive; sessions and cursors do not |
| Safe errors and logs | `test_credentials_never_appear_in_public_responses_or_error_logs`, `test_storage_failures_fail_closed_and_password_update_failure_revokes_sessions` | Sensitive values and dependency exception details do not appear in sampled responses/logs; storage failures do not grant access |
| Failed writes | `test_library_storage_error_rolls_back_and_never_reports_success` | An injected error after SQL write returns an error and leaves the old record intact |

The tests inject a fake monotonic clock and a sleep recorder to check expiry
and delays quickly. The production app uses the real clock and sleep. Some
negative tests inject storage errors, malformed stored hashes, or smaller
capacity limits. Other negative tests replace a hashing function with an error
to prove oversized input never reaches it. No successful login test mocks
password verification, and there is no test-only HTTP authentication bypass.
Fixture passwords are used only in temporary test databases.

The benchmark used Python 3.15.2 on Windows 11, with 19,456 KiB memory, two
iterations, and one lane. Across ten samples, median hashing took 17.05 ms and
median verification took 17.36 ms. No statistical timing-side-channel analysis
or production load test has been run.

## Durable storage checks

Run only the storage tests from `assigns/10/`:

```text
python -B -m unittest MySolution.tests.test_storage -v
```

`tests/test_storage.py` contains 18 storage tests. Together with the 48
authentication tests, the full backend suite contains 66 tests. All passed on
December 11, 2026. The storage tests use temporary databases and real SQLite;
the restart test also uses real loopback HTTP connections to child processes.

| Requirement | Test name | Observed result |
| --- | --- | --- |
| Durability settings and repeatable schema setup | `test_connection_durability_settings_and_idempotent_schema` | Every checked connection enables foreign keys/FULL; WAL and repeatable init preserve records |
| Atomic schema creation | `test_schema_initialization_is_atomic` | Injected failure rolls back both tables and schema version; setup can be retried |
| Safe initial-schema policy | `test_unknown_and_unversioned_schemas_are_not_reset` | Unsupported/unversioned data is refused and kept |
| Online WAL backup without protocol secrets | `test_online_backup_captures_wal_and_excludes_protocol_secrets` | Snapshot includes committed WAL changes and no raw test password, session ID, CSRF token, or adjacent environment-file contents; password verifiers remain sensitive |
| Consistent backup during HTTP writes | `test_online_backup_is_consistent_during_http_writes` | Captured case count, order, and collection revision agree while a writer runs |
| Separate backup files and no overwrite | `test_backup_refuses_same_files_sidecars_and_overwrite` | Same-file aliases, live WAL destination, and existing backups are refused |
| Schema, ownership, and stored-data validation | `test_check_rejects_corrupt_schema_owners_payload_and_verifiers` | Corrupt files, unknown versions/tables, broken owners, invalid payloads/metadata, and unsupported verifiers fail checks and cannot become successful backups |
| Restore requires a stopped app | `test_restore_refuses_running_server` | Direct call and CLI refuse while the live app holds its process lock |
| Validate before replacing live data | `test_invalid_restore_does_not_touch_live_data` | Invalid candidate leaves the live file unchanged and creates no prior-store archive |
| Restore data, password state, and safe session behavior | `test_restore_preserves_previous_store_and_revokes_old_sessions` | Program and ordered value/error cases return exactly to the backup state; the old password works and an old session fails; previous data is archived |
| Recover a corrupt live store | `test_restore_can_replace_a_corrupt_store` | Valid snapshot replaces a corrupt file and preserves the original bytes in an archive |
| Ownership and revision rules survive restore | `test_restored_accounts_keep_ownership_revisions_and_private_cursors` | Both users keep their own records; uniqueness/revisions remain correct; old cursors and cross-account operations fail |
| Documented CLI operations | `test_cli_commands_round_trip_and_safe_errors` | Check, backup, and restore subprocess commands succeed; bad inputs produce nonzero safe JSON errors |
| Crash around commit | `test_process_kill_before_during_and_after_commit_keeps_whole_collection` | Before-commit kill retains old state; after-commit kill retains the complete new state; a racing kill gives one of those states; integrity/ownership checks pass after each |
| Crash around restore replacement | `test_interrupted_restore_blocks_startup_and_can_be_completed` | Actual process kills before and after file replacement leave a marker that blocks startup; rerunning restore completes recovery |
| Clean service restart through actual HTTP | `test_actual_http_clean_process_restart_retains_accounts_and_data` | Child server stops cleanly and a new process reloads the account, program, and collection; old cookie fails and a real password login succeeds |
| Commit errors cannot be reported as saves | `test_commit_failure_is_an_http_error_and_rolls_back` | Injected commit errors return HTTP 500 and leave programs/cases unchanged |
| Storage does not execute source or SQL-like input | `test_source_and_sql_like_names_are_stored_without_execution` | Invalid LAMBDA text and a SQL-like name are stored literally; account table remains intact |

`tests/storage_worker.py` is a test-only subprocess helper. For commit tests,
the child performs a real authenticated HTTP-layer mutation and stops at a
connection wrapper's commit barrier. The parent kills that child using the OS
process-termination operation. The before/after barriers do not change SQLite's
commit behavior; the racing case runs the real commit while termination races it.
The restore barriers similarly pause around real file replacement. There is no
production crash endpoint or environment variable that enables these helpers.

All modified child processes are temporary fixtures. The real HTTP restart
server uses an OS-assigned loopback port. Other tests use the HTTP test client.
The tests do not simulate physical power failure, a failing disk, or a public
deployment. File locks and atomic replacement were exercised on Windows; the
POSIX lock/sync branches have not been run here.

See [STORAGE.md](STORAGE.md) for manual init/check/backup/restore commands and
the exact recovery procedure. The backup API does not copy project directories
or environment files. Restore necessarily returns password verifiers to the
backup's point in time; this is demonstrated rather than hidden.

## Run the contract checks

Use Python 3.12 or later. From `10/MySolution/`, run:

```text
python -m pip install -r tools/requirements-contract.txt
python -B tools/check_contract.py
```

The checker uses PyYAML, openapi-spec-validator, and jsonschema. These are
documentation-checking dependencies, not application dependencies.

## Observed results

The checker was run on December 11, 2026. All checks passed.

| Requirement | Check | Observed result |
| --- | --- | --- |
| Valid OpenAPI contract | Parse YAML and validate OpenAPI 3.1, including local RPC schema references | Passed |
| Every protected operation requires a session | Inspect all library operations, logout, current-user lookup, and password change | 16 operations passed |
| Every unsafe REST operation requires Origin and CSRF | Inspect POST, PUT, and DELETE parameters and `403` responses | 13 operations passed |
| Request and response examples match their schemas | Validate each OpenAPI example, including shared error examples, with date-time checking | 96 examples passed |
| Schema definitions are valid | Check every component schema against JSON Schema Draft 2020-12 | Passed |
| Inputs cannot declare an owner | Check that input schemas exclude extra fields and do not define owner IDs | Passed |
| Examples and links can be read locally | Parse fenced JSON examples and check Markdown and OpenAPI file references | Passed |

The examples use placeholder passwords and made-up IDs. The OpenAPI examples
use repeated `A` or `B` characters as visibly fake tokens that have the required
length. No example contains a real account credential.

## Studio integration: observed December 12, 2026

The full command above passed **70 Python test methods**, including the 66
existing backend/storage tests and four studio methods. The client-unit method
also ran **18 JavaScript tests** (13 retained studio tests and five auth-adapter
tests), all passing. The separate contract checker passed all checks, including
96 schema examples. Environment: Windows, Python 3.15.2, Node.js 26.13.0 and
headless Chrome 158.0.8127.108. The full suite completed in about 29 seconds.

Run only the studio checks with:

```text
python -B -m unittest MySolution.tests.test_studio -v
```

Node.js 22+ and an installed Chrome/Edge/Chromium are required. If necessary,
set `STUDIO_BROWSER` to the browser executable. The browser launches hidden,
uses a temporary profile, and closes when the test ends. A missing Node/browser
is reported as a skipped test, not a successful demonstration. In Codex's
Windows sandbox, browser debugging stalled; the successful full run used
approved execution outside the sandbox.

| Test | Boundary and observed result |
| --- | --- |
| `test_authenticated_adapters_real_http_persistence_and_lambda3` / `integration.mjs` | Registers isolated accounts; verifies actual passwords; saves/reloads via HTTP and SQLite; checks stale revisions, 401 draft retention, relogin, cross-account 404/list isolation, password change, case editing/deletion and record deletion. Runs real value/syntax/type cases and checks case IDs and captured sources. |
| `test_browser_account_workflows_and_preserved_drafts` / `browser-smoke.mjs` | Actual account forms register/sign in, save and reload a program, then save a collection. Test-only browser cookie clearing triggers a real server 401 on save; all three editor drafts survive relogin. A second request refreshes CSRF and changes the program: UI reports 403, then stale conflict after explicit retry, retaining the draft. Real LAMBDA3 produces three passing results with snapshot details. Sign-out/relogin and password change retain drafts. No JavaScript exceptions, application browser storage or readable session cookie; controls fit a 390px viewport. |
| `test_public_pages_assets_and_rpc_are_separate_from_library` | Public account pages and allowlisted assets load; missing/traversal assets return 404; anonymous library request returns 401; public real RPC typechecks `40 + 2`. |
| `test_client_units` / `legacy-studio.test.mjs`, `auth.test.mjs` | Unit checks cover conditional headers, pagination, errors/timeouts, no write replay, token bootstrap/rotation/expiry, 401 notification, explicit retry after 403, rate limits, exact result comparisons and immutable run snapshots during concurrent edits. |

Successful integration uses no mocked password verification or LAMBDA3.
`integration.mjs` has a **test-only Node cookie jar**, because Node fetch does
not manage browser cookies. Production JavaScript delegates cookies to the
browser and cannot read the session ID. `browser-smoke.mjs` uses only browser
automation, isolated fixture accounts/passwords and a temporary SQLite store.
Its cookie clearing models loss of authentication; actual idle/absolute expiry,
revocation and restart are independently covered by the backend tests above.
Unit tests deliberately fake transport responses, errors and delayed execution
to test failures and snapshot association. Those unit checks do not count as
the real LAMBDA3 demonstration.

The test-only temporary credentials are not deployment credentials. No default
account, public test-control endpoint or authentication bypass is installed.

## Remaining limits

Physical power loss and storage hardware failures have not been tested.
HTTPS cookie flags were checked through the HTTP test client, not a public
HTTPS deployment. Manual browser keyboard/screen-reader review is not claimed.
The report and slides are now prepared; student review and delivery of the live
presentation remain. The contract checker alone cannot verify server behavior.

## Mandatory-requirement audit: December 12, 2026

The final full run passed **153 Python test methods with zero failures or
skips**, plus **18 JavaScript unit checks** invoked by the studio test. It took
54.283 seconds on the Windows/Python/Node/Chrome environment listed above.
The contract checker passed again, including all **96 OpenAPI examples**.
The trace command produced type `sint`, value `42`, and both generated main
bodies shown in EXPLANATION.md.

| Module | Methods | Evidence |
| --- | ---: | --- |
| `test_auth.py` | 49 | Credential/session/CSRF/isolation checks plus Unicode username alias rejection |
| `test_database_regression.py` | 43 | Assign09 CRUD, validation, revisions, pagination and concurrency on authenticated SQLite |
| `test_rpc.py` | 38 | Assign07 RPC regression through the integrated application's public execution route |
| `test_storage.py` | 18 | Durability, process-crash, backup/restore and actual HTTP restart |
| `test_studio.py` | 5 | Real adapters/browser flow, public-route checks, JS units and standalone submission execution |

Run these with the full-suite command above. Individual checks can also run
from `assigns/10/`:

```text
python -B -m unittest MySolution.tests.test_database_regression MySolution.tests.test_rpc -v
python -B -m MySolution.tools.explain_trace
```

| Requirement | Representative tests | Observed result |
| --- | --- | --- |
| ASCII before username normalization | `test_username_rules`, `test_nonascii_username_cannot_alias_an_ascii_account_at_login` | Kelvin-sign names cannot register or sign in as ASCII `kate`; uppercase ASCII succeeds |
| Retained CRUD validation and limits | `test_missing_wrong_blank_and_unknown_fields`, `test_field_size_limits_and_utf8_bytes`, `test_expected_shapes_and_no_partial_case_change`, `test_case_validation_on_add_and_update`, `test_exact_field_limits_are_accepted` | Invalid requests fail atomically; legal boundaries/defaults remain accepted |
| Revisions and ordered cases | `test_stale_updates_deletes_and_missing_headers`, `test_case_mutations_require_current_collection_header`, `test_noop_updates_increment_once_and_preserve_creation_time`, `test_ordered_case_crud` | 428/400/409 behavior, case order and exactly one revision increment are preserved |
| Immutable library snapshots | `test_snapshot_pagination_survives_changes_and_retries`, `test_collection_snapshot_preserves_edited_metadata_and_cases`, `test_program_deletion_does_not_change_case_snapshot` | Captured pages/cases retain content after edit/delete and retries |
| Concurrent writes | `test_concurrent_updates_exactly_one_succeeds`, `test_concurrent_creates_enforce_unique_names`, `test_concurrent_case_updates_exactly_one_succeeds` | Exactly one conflicting operation succeeds and stored state agrees |
| Real interpreter | `test_interpret_arithmetic`, `test_interpret_factorial`, `test_interpret_tuple`, `test_provided_list_library` | Correct actual types/values, including recursion and bundled library |
| Both compiler targets and execution boundary | `test_compile_both_targets_returns_unchanged_code`, `test_compile_does_not_execute_generated_code` | Python/JavaScript code returned unchanged; `1 / 0` compiles without executing |
| RPC validation and safe errors | `test_malformed_json`, `test_invalid_envelopes`, `test_syntax_errors`, `test_type_errors`, `test_unbound_variable_rejected`, `test_backend_failure_is_logged_without_leaking_details` | Correct protocol/phase errors; internal details stay out of response/logs |
| Limits and closure privacy | `test_oversized_source_rejected_in_bytes`, `test_source_at_size_limit_is_accepted`, `test_function_results_hide_closure_internals` | UTF-8 byte limits enforced; closures return safe labels |
| Actual timeout and worker cleanup | `test_timeout_stops_worker_and_batch_continues` | Slow Fibonacci times out, worker stops, later batch member/next call succeed |
| Notifications/batches | `test_notification_reaches_dispatch_handler`, `test_notifications_suppress_method_and_parameter_errors`, `test_batch_matches_ids_and_omits_notifications` | Notifications execute without replies; call results retain IDs |
| Self-contained source | `test_submission_runs_without_sibling_assignments` | Copied submission loads UI, rejects anonymous library access, interprets and compiles both targets without sibling folders |

`test_database_regression.py` uses a **test-only authenticated Flask client**.
It registers/logs in through real HTTP-layer calls and shares the genuine
session/token among concurrent fixture clients without bypassing server checks.
Responses use the retained Assign09 library schema in
`tests/fixtures/assign09.schema.json`; auth examples use OpenAPI checks. The
former fresh in-memory-service case now uses an independent temporary database.
Actual same-database restart persistence is tested separately by auth/storage.

`test_rpc.py` retains 38 Assign07 cases, now mounted on the integrated app with
temporary SQLite and the actual dispatcher. Its injected internal-error test
requires safe logging without tracebacks. Sample `.lam` libraries are bundled
under `Assig07/LAMBDA3/mylib/`. The standalone test excludes databases, backups,
environment files and dependency/cache directories from its temporary copy.

Successful verification/execution remains real. Negative cases inject clocks,
storage errors or transport failures as identified above; no production
authentication bypass or test-control route is installed. See
[SUBMISSION-CHECKLIST.md](SUBMISSION-CHECKLIST.md) for the numbered testing
obligations and human presentation requirements. Passing tests support the
stated local behaviors, not production security, hardware fault tolerance or
student understanding.
