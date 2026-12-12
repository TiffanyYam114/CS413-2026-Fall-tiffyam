AI used: Codex

## Prompt 1

### Prompt:
Implement Task 1: Extend the API contract. Reuse Assign09 code where useful.

### Output Review and Testing:
Codex added `API.md` and `openapi.yaml`. I reviewed `API.md` and checked that the login flow, CSRF protection, ownership rules, database behavior, and examples made sense. In `openapi.yaml`, I compared the routes, fields, and status codes against `API.md`. Codex also added `check_contract.py`, which checks the documentation and API definitions. All tests pass.

## Prompt 2

### Prompt:
Implement Task 2: Implement password authentication and session security.

### Output Review and Testing:
Codex reused the Assign09 HTTP transport, library rules, validation, and inputschemas and added separate authentication policy, password-hashing, service, and HTTP modules. Codex also added `test_auth.py`, which tests the backend through HTTP requests, using real Argon2id password verification and temporary SQLite databases. All tests pass.

## Prompt 3

### Prompt:
Implement Task 3: Implement durable storage.

### Output Review and Testing:
Codex extended the existing SQLite adapter with explicit schema setup and validation, process locks, and maintenance commands for integrity checks, online backup, and offline restore. Codex also added `test_storage.py`, which tests for schema setup, database settings, backups, validation, and restoration. All tests pass.

## Prompt 4

### Prompt:
Implement Task 4: Integrate and test the studio.

### Output Review and Testing:
Codex added the browser authentication adapter and account forms, connected authenticated storage requests, preserved drafts across 401 and sign-out, and added real HTTP and headless-browser integration checks. Codex also added `test_studio.py`, which tests for real integration, browser workflows, public/protected routes, and JavaScript unit tests. All tests pass.
## Mandatory-requirement review

### Prompt

Review the assignment document again and make sure all requirements are met,
not including the optional extensions.

### AI assistance and validation

Codex reviewed the mandatory implementation, tests, documentation and presentation
requirements. It fixed non-ASCII username aliasing during lowercasing, added a
registration/login regression, ported 43 Assign09 database tests to authenticated
SQLite and ported 38 Assign07 RPC checks to the integrated app. It bundled the
documented sample libraries and added a standalone-copy check. It prepared
EXPLANATION.md, an HTML slide deck with speaker notes, a reproducible language
trace command and SUBMISSION-CHECKLIST.md. The full 153-method Python suite,
18 JavaScript checks and contract checks passed. The student must still review
and understand the generated materials and personally deliver the live
walkthrough. No completed student review/presentation is claimed here.
