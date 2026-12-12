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