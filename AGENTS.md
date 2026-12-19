# Project Rules: raptorqr-py

- **Source of truth for wire format:** `_ref/RaptorQR` (read-only; NEVER modify files inside `_ref/`).
- **Zero guessing:** Verify every header offset, endianness, sentinel byte, CRC-32C byte order, metadata envelope, and `raptorq` MTU parameter directly from `_ref/RaptorQR` before coding.
- **Scope:** Port the modern RaptorQ path only. Skip deprecated `legacy_rlnc` code and skip bundling/serving the web frontend (`--serve`).
- **Environment:** Use `uv` for virtualenv/deps, `ruff` for lint/format, `mypy` for strict typing, and `pytest` for tests.
- **Definition of done per phase:** All tests, `ruff check`, and `mypy src` must pass before moving to the next phase.