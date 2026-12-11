# Contract checks

Only Assignment 10 Task 1 is complete here. These checks validate the API
documents and examples. They do not prove that a running server protects data
or recovers after a crash.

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

Tasks 2–4 must implement and test the actual HTTP, authentication, authorization,
database, and browser behavior. Password-hash benchmarking, timing behavior,
session rotation and expiry, CSRF enforcement, user isolation, throttling,
restart/crash recovery, backup/restore, and a real LAMBDA3 studio demonstration
have not been run for Assignment 10. The contract checker cannot verify these.
