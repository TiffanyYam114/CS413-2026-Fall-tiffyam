# Testing

Tasks 1 and 2 provide the contract and password-authenticated backend.
The HTTP tests use Flask's HTTP test client, real Argon2id verification, and
real SQLite files in temporary directories. They do not start the studio or
call LAMBDA3. No database or working account credential is submitted.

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

## Run the checks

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

## Checks still needed

Tasks 3 and 4 must finish controlled process-termination tests around commit,
integrity and backup/restore commands, browser account screens/adapters,
unsaved-edit preservation across session expiry, and a real LAMBDA3 studio
demonstration. Clean app recreation and injected transaction rollback have
been checked; these do not replace the required crash/recovery demonstration.
HTTPS cookie flags were checked through the HTTP test client, not a public
HTTPS deployment. Full Assign09 regression coverage and the final presentation
also remain. The contract checker alone cannot verify server behavior.
