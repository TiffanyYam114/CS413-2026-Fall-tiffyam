AI used: Codex

## Prompt 1

### Prompt:
Implement Task 1: Extend the API contract. Reuse Assign09 code where useful.

### Output Review and Testing:
Codex added `API.md` and `openapi.yaml`. I reviewed `API.md` and checked that the login flow, CSRF protection, ownership rules, database behavior, and examples made sense. In `openapi.yaml`, I compared the routes, fields, and status codes against `API.md`. Codex also added `check_contract.py`, which checks the documentation and API definitions. All tests pass.
