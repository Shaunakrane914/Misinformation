# Aegis Protocol — Test Suite

**3,100+ automated tests across 7 Python layers + 14 frontend Node test suites** — offline, deterministic, and fast.

| Layer | Path | Description |
|-------|------|-------------|
| Unit | `tests/unit/` | Fast, isolated component & TDD regression tests |
| Integration | `tests/integration/` | FastAPI TestClient multi-component workflows |
| Security | `tests/security/` | SSRF, XSS, auth, rate limiting & adversarial inputs |
| Chaos | `tests/chaos/` | Fault injection and resilience |
| Contract | `tests/contract/` | Upstream fixture contracts |
| Benchmarks | `tests/benchmarks/` | Performance regression |
| Retrieval | `tests/retrieval_benchmark/` | Frozen Cranfield retrieval fixtures |
| Frontend | `tests/frontend/` | Node VM DOM/JS truth & security tests |

## Running
```bash
python -m pytest tests/ -q                  # All Python tests
python -m pytest tests/unit -q              # Unit only
python -m pytest tests/security -q          # Security only
python scripts/validation/verify_frozen_benchmarks.py
```

## Frozen Datasets
`tests/retrieval_benchmark/*.jsonl` — **never modify**. Protected per AGENTS.md and verified by `scripts/validation/verify_frozen_benchmarks.py`.
