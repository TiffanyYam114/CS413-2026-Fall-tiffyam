AI used: Codex

## Prompt 1

### Prompt:
Implement task 1: specify the service. Write `API.md` containing the required information. Write a JSON schema for the request and response bodies instead of OpenAPI documentation for the REST routes and payloads.

### Output Review: 
Codex added `API.md` and `api.schema.json`. I reviewed `API.md` to make sure it had all the required information. In the JSON schema `api.schema.json`, `ProgramInput` accepts name, source, and optional description. A returned `Program` also requires server-generated fields: id, timestamps, and revision. It also contains schemas for health responses and error responses.