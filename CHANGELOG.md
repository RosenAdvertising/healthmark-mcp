# Changelog

Notable changes to this project are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [semantic versioning](https://semver.org/).

## [0.2.0] - 2026-12-16

### Added

- Explicit `readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint` annotations and a display title on all 8 tools.
- Server instructions that state the scope, the single submission, capped results and partial coverage, protected health information and error codes.
- Four prompts: `find_record_source`, `track_roi_request`, `review_open_requests` and `prepare_attorney_request`.
- Four resources: `healthmark://capabilities` (JSON generated from the live registry), `healthmark://guide/workflows`, `healthmark://reference/workflows` and `healthmark://reference/safety`.
- `server.json` registry metadata, `SECURITY.md` and this changelog.
- An offline contract test, `tests/test_gold_standard_contract.py`, driven by a synthetic vendor mock that records any write.

### Changed

- Tool errors now read `CODE: reason. Next step.` with the codes `AUTH_FAILED`, `PERMISSION_DENIED`, `NOT_FOUND`, `VALIDATION_ERROR`, `RATE_LIMITED`, `UPSTREAM_ERROR`, `TIMEOUT` and `UNSUPPORTED`. They include the HTTP status when known, but no longer include HealthMark's error text or the `Error executing tool` prefix. Local Task checks still name the field that failed. Arguments that fail the input schema, such as a missing `task_id`, are still rejected by the MCP SDK with its own `Error executing tool` validation message.
- A failed or timed-out `create_attorney_roi_request` tells the user to check `experimental_list_roi_requests` before resubmitting, because the request may have been created. Only a failed Task `POST` carries this warning: OAuth token failures, which occur before any Task is sent, say that no request was submitted.
- An OAuth token request that ends in HTTP 429 now returns `RATE_LIMITED` instead of `AUTH_FAILED`, and a token request that times out returns `TIMEOUT` without a resubmission warning.
- `create_attorney_roi_request` is annotated `destructiveHint=true` because the submission is irreversible: it transmits patient data and an attachment, and this server cannot withdraw it. It remains a write and is not idempotent.
- Filter advice for capped results now applies only to `search_record_sources`. `search_payers` and `experimental_list_roi_requests` accept only `limit`, so their guidance says results past the first 100 cannot be reached.
- `create_attorney_roi_request` without `confirm=true` now returns an error result when called directly, instead of raising `ValueError`. Its `confirm` parameter is unchanged.
- Search and list tool descriptions state that results are capped at `limit` and that `pagination.has_more` marks a partial result.
- The `httpx` and `httpcore` loggers are raised to `WARNING` so request URLs stay out of the server log.

## [0.1.0]

### Added

- Eight tools for HealthMark Exchange FHIR R4 release-of-information requests, record sources and payers over stdio, with an opt-in stateless Streamable HTTP mode.
