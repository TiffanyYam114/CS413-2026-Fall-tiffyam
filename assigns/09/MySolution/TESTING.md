# Assignment 9 testing

Run from `assigns/09`:

```powershell
python -B -m unittest discover -s MySolution/tests -t . -v
```

There are 43 database tests and 4 studio/submission tests. One studio test
runs a separate suite of 16 JavaScript checks. Another drives a real
headless browser. No manually running servers are needed.

`tests/test_database.py` uses Flask's HTTP test client. Each test starts
with an empty memory store. Fixtures are created through the public HTTP
interface. Database tests do not execute LAMBDA source. Successful record
responses and error envelopes checked by the test helper are validated
against the published JSON Schema, with timestamp format checking enabled.

## Required assignment coverage

This table follows the nine numbered requirements in Task 4. The detailed
tables below list the additional edge cases and client checks.

| Requirement | Tests that demonstrate it |
| --- | --- |
| 1. Health, content types, malformed/invalid requests | `DatabaseTests.test_health_and_empty_lists`, `test_json_parsing_and_media_types`, `test_malformed_json_and_media_types_on_every_write_route` |
| 2. Program and collection create/list/get/update/delete | `DatabaseTests.test_program_crud_and_defaults`, `test_collection_crud_preserves_cases`, `test_list_defaults_page_edges_and_tied_timestamps` |
| 3. Case add/update/delete and ordered retrieval | `DatabaseTests.test_ordered_case_crud` |
| 4. Missing, wrong, blank, oversized, and unknown fields | `DatabaseTests.test_missing_wrong_blank_and_unknown_fields`, `test_program_update_validation_leaves_all_fields_unchanged`, `test_collection_validation_on_create_and_update`, `test_case_validation_on_add_and_update`, `test_exact_field_limits_are_accepted` |
| 5. Duplicate names, unknown IDs, page/cursor boundaries | `DatabaseTests.test_duplicate_names_and_scopes`, `test_duplicate_collection_and_case_updates_are_atomic`, `test_unknown_ids_and_case_errors_leave_existing_collection_unchanged`, `test_query_and_cursor_boundaries`, `test_list_defaults_page_edges_and_tied_timestamps` |
| 6. Revisions, stale updates/deletes, no partial mutation | `DatabaseTests.test_stale_updates_deletes_and_missing_headers`, `test_stale_case_operations_leave_parent_unchanged`, `test_failed_validation_and_duplicate_update_leave_record_unchanged`, `test_noop_updates_increment_once_and_preserve_creation_time` |
| 7. Concurrent attempts using one revision: exactly one succeeds | `DatabaseTests.test_concurrent_updates_exactly_one_succeeds`, `test_concurrent_case_updates_exactly_one_succeeds` |
| 8. Collection deletion removes cases; program deletion leaves snapshots intact | `DatabaseTests.test_collection_deletion_removes_every_case_and_releases_names`, `test_program_deletion_does_not_change_case_snapshot` |
| 9. Studio saves/reloads a program and runs expected success/error cases through real LAMBDA3 | `StudioTests.test_client_modules_and_real_service_integration`, `test_browser_workflows`; JavaScript checks `live save/reload and stale-save recovery preserve the newer server copy` and `live collection CRUD and execution use the real LAMBDA3 service` |

## Coverage

All names below are methods of `DatabaseTests`.

| Behavior | Test names |
| --- | --- |
| Health, empty lists, response content types | `test_health_and_empty_lists` |
| Program CRUD, name trimming, defaults, timestamps, ETags | `test_program_crud_and_defaults` |
| Collection CRUD, metadata updates, removal of embedded cases | `test_collection_crud_preserves_cases` |
| Case CRUD, stable IDs and order, parent revisions | `test_ordered_case_crud` |
| Program edits/deletes leave case snapshots intact | `test_program_deletion_does_not_change_case_snapshot` |
| Missing, wrong, blank, null, and unknown fields | `test_missing_wrong_blank_and_unknown_fields` |
| Field limits and multi-byte UTF-8 source | `test_field_size_limits_and_utf8_bytes` |
| Exact expected-outcome shapes and unchanged parent after invalid case input | `test_expected_shapes_and_no_partial_case_change` |
| Trimmed-name uniqueness, case sensitivity, separate scopes | `test_duplicate_names_and_scopes` |
| Missing preconditions and stale program/collection updates/deletes | `test_stale_updates_deletes_and_missing_headers` |
| Missing records/cases take priority over missing or stale revisions | `test_missing_records_take_precedence_over_revision_headers` |
| Invalid revision syntax, very large stale revisions | `test_invalid_revision_header_formats` |
| Failed validation/duplicate update leaves every record field unchanged | `test_failed_validation_and_duplicate_update_leave_record_unchanged` |
| Stale case writes leave parent unchanged | `test_stale_case_operations_leave_parent_unchanged` |
| Malformed JSON, duplicate keys, invalid Unicode, non-finite numbers, media types | `test_json_parsing_and_media_types` |
| HTTP body limit and bodyless GET/DELETE | `test_body_limit_and_bodyless_methods` |
| Unknown routes, extra slashes, unsupported methods, Allow headers, invalid IDs | `test_routes_methods_and_path_ids` |
| Query validation, invalid cursors, page size bounds | `test_query_and_cursor_boundaries` |
| Stable snapshot representations after live edits/deletes/additions, retries, wrong route/limit, restart | `test_snapshot_pagination_survives_changes_and_retries` |
| Collection snapshots preserve embedded cases after deletion | `test_collection_snapshot_includes_original_cases` |
| Total-record capacity includes cases; deletion frees space | `test_record_capacity_and_deletion_frees_space` |
| Real 100-case boundary | `test_case_capacity` |
| Snapshot capacity keeps old cursor chains and single-page reads working | `test_snapshot_capacity_keeps_existing_cursors` |
| Two simultaneous updates: one success and one conflict | `test_concurrent_updates_exactly_one_succeeds` |
| Two simultaneous case additions use the parent revision | `test_concurrent_case_additions_use_parent_revision` |
| Two simultaneous creates cannot duplicate a name | `test_concurrent_creates_enforce_unique_names` |
| Safe JSON internal error and no changes after failed storage write | `test_internal_failure_is_json_and_does_not_change_record` |
| Copies cannot mutate stored records; separate apps start empty | `test_store_and_service_return_independent_copies` |
| Missing/wrong/blank/oversized fields and server-managed fields rejected on program PUT | `test_program_update_validation_leaves_all_fields_unchanged` |
| Collection validation on both POST and PUT; clients cannot replace cases | `test_collection_validation_on_create_and_update` |
| Case validation on both POST and PUT, including nested expectations | `test_case_validation_on_add_and_update` |
| Inclusive name, UTF-8 source, description, and expected-value limits | `test_exact_field_limits_are_accepted` |
| Duplicate collection/case rename leaves every saved field unchanged | `test_duplicate_collection_and_case_updates_are_atomic` |
| Every case mutation requires a valid current parent revision | `test_case_mutations_require_current_collection_header` |
| No-op updates increment exactly once and preserve creation time | `test_noop_updates_increment_once_and_preserve_creation_time` |
| Default page size 50, maximum 100, final page, retries, and tied timestamps ordered by ID | `test_list_defaults_page_edges_and_tied_timestamps` |
| Snapshot preserves old collection metadata and cases after edits, deletion, and later additions | `test_collection_snapshot_preserves_edited_metadata_and_cases` |
| Unknown program/collection/case IDs; missing targets precede revision errors | `test_unknown_ids_and_case_errors_leave_existing_collection_unchanged` |
| Cascade deletion verified through HTTP, empty list, and safe name reuse | `test_collection_deletion_removes_every_case_and_releases_names` |
| Concurrent case PUTs: one complete winner, one conflict, one revision increment | `test_concurrent_case_updates_exactly_one_succeeds` |
| A new service instance has no live records or old cursors | `test_new_service_has_no_records_or_old_cursors` |
| Published schema and every JSON example in API.md remain valid | `test_published_schema_and_documented_json_examples` |
| Malformed JSON and unsupported/missing content types on all six POST/PUT routes | `test_malformed_json_and_media_types_on_every_write_route` |

Record-capacity and snapshot-capacity tests temporarily lower their limits
to 3 and 1 so the boundary tests stay small. They still create records and
request pages through HTTP. The collection case-limit test uses the actual
limit of 100. Concurrent tests use a separate HTTP client per thread and a
barrier to release both requests together.

Concurrency tests do not assume which caller wins. They verify one success,
one conflict, the winner's complete saved representation, and the final
revision. Timestamp-ordering tests give records the same creation time to
exercise the ID tie-breaker. A new application instance models a new
service lifetime without depending on files or existing saved data.

## Studio checks

`test_studio.py` starts temporary database, LAMBDA3, and studio servers on
available local ports. It shuts them down after testing. It needs Node.js
22+; the browser test also needs Chrome or Edge. Missing tools produce an
explicit skip, rather than a claim that the integration passed.

| Behavior | Test |
| --- | --- |
| JSON error when database or execution server is unavailable | `StudioProxyTests.test_unavailable_services_give_useful_errors` |
| Submission works when only MySolution is copied, without sibling assignments | `StudioProxyTests.test_submission_runs_without_sibling_assignment_files` |
| JavaScript adapter, editor state, runner, and real HTTP services | `StudioTests.test_client_modules_and_real_service_integration` |
| Real browser save/reload, unsaved edits, stale conflict recovery, case CRUD, collection reload, success/error/failure results, editing during a run, and narrow layout | `StudioTests.test_browser_workflows` |

The JavaScript suite in `tests/studio.test.mjs` has these 16 named checks:

| Behavior | JavaScript test name |
| --- | --- |
| Pagination | `storage adapter follows cursors without changing page size` |
| Conditional writes and bodyless deletes | `adapter sends exact conditional tags and isolates REST details` |
| Stale saves do not retry | `adapter exposes API conflicts without retrying or changing the tag` |
| Client error handling | `transport reports network failures, invalid JSON, HTTP errors, and timeouts` |
| Invalid response shapes | `adapter rejects incomplete records and malformed lists` |
| Syntax/type mapping | `execution client maps real syntax and type-check categories` |
| Operational errors do not pass as language errors | `timeouts and internal RPC errors cannot pass as expected language errors` |
| RPC response validation | `execution client rejects wrong IDs and unformatted results` |
| Exact expectation matching | `value comparison is exact and failures never match error expectations` |
| Stable run inputs during edits | `collection run keeps original IDs, sources, and expectations while edits occur` |
| Continue after failures | `one execution failure does not stop later cases` |
| Unsaved edits and explicit reload | `editor tracks unsaved edits and retains them until an explicit reload` |
| Independent metadata and case drafts | `saving metadata preserves an unfinished case; saving a case preserves metadata edits` |
| Served page and assets | `live studio serves HTML and JavaScript assets` |
| Real program save/reload and conflict recovery | `live save/reload and stale-save recovery preserve the newer server copy` |
| Real collection/case CRUD and success, syntax error, type error, mismatch, and continued execution | `live collection CRUD and execution use the real LAMBDA3 service` |

The headless browser check uses Node's built-in WebSocket to drive a
temporary Chrome profile. It does not require Playwright or Selenium.
It also checks for uncaught JavaScript exceptions. No execution mock is
used in the live-service or browser demonstrations. Test doubles are used
only for deterministic client error and state tests.

The browser check demonstrates three passing cases and one intentional
mismatch. The case after the mismatch still passes. Edits to a case's
source and expectation during the run remain unsaved, while the result
keeps the earlier saved source and expectation. It also verifies that the
page fits a 390-pixel viewport without page-level horizontal overflow.