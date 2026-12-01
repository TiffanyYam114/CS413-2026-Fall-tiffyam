AI used: Codex

## Prompt 1

### Prompt:
Implement task 1: specify the service. Write `API.md` containing the required information. Write a JSON schema for the request and response bodies instead of OpenAPI documentation for the REST routes and payloads.

### Output Review:
Codex added `API.md` and `api.schema.json`. I reviewed `API.md` to make sure it had all the required information. In the JSON schema `api.schema.json`, `ProgramInput` accepts name, source, and optional description. A returned `Program` also requires server-generated fields: id, timestamps, and revision. It also contains schemas for health responses and error responses.

## Prompt 2

### Prompt:
Implement task 2: database service.

### Output Review:
Codex added `database_.py` files. These files divide the service into separate responsibilities: `database_app.py` receives HTTP requests, calls the service, and returns JSON and status codes; `database_validation.py` does input validation; `database_service.py` applies CRUD operations; `database_store.py` defines the storage interface; `database_errors.py` defines errors. Codex also added `test_database.py`, which tests CRUD operations, test cases, input validation, and HTTP status codes. Running the file with `python -B -m unittest discover -s MySolution/tests -t . -v` passes all tests.

## Prompt 3

### Prompt:
Implement task 3.

### Output Review:
Codex added a local browser studio, a REST storage adapter, an execution client, and separate editor state. A small studio server forwards requests to the existing database and LAMBDA3 services. Codex used the Sites skill
in local-only mode. A headless browser check verified program save/reload, stale-save conflicts, case editing, and displayed test results. Codex also added `test_studio.py`, which checks that the browser, database, and LAMBDA3 service work together. Running the file with `python -B -m unittest MySolution.tests.test_studio -v` passes all tests.

## Prompt 4

### Prompt:
Implement task 4: test and document. Make sure all required tests are included.

### Output Review:
I reviewed the test files to make sure all nine required tests were included. Running all tests with `python -B -m unittest discover -s MySolution/tests -t . -v` passes all tests. `TESTING.md` maps all nine assignment requirements to test names and records the final observed results. 