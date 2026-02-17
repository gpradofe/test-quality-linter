# Test Quality Linter

A GitHub Action that detects garbage tests — tautological assertions, empty tests, weak coverage, and more.

## Supported Languages

- **Python** — pytest & unittest patterns
- **Rust** — `assert!`, `assert_eq!`, `#[test]`
- **TypeScript/JavaScript** — Jest/Vitest `expect()` patterns

## What It Catches

| Rule | Severity | Example |
|------|----------|---------|
| `tautological` | Error | `assert True`, `expect(true).toBe(true)`, `assert_eq!(1, 1)` |
| `empty-test` | Error | Test functions with only `pass` or empty body |
| `no-assertions` | Error | Test functions with zero assertions |
| `except-pass` | Error | `except: pass` swallowing errors in tests |
| `few-assertions` | Warning | Tests with < N assertions (configurable) |
| `weak-assertion` | Warning | `assert x is not None` alone, `.toBeDefined()` only |
| `mock-heavy` | Warning | >80% of test is mock setup |
| `mock-no-verify` | Warning | Mocks used but never verified |
| `skip-no-comment` | Warning | `test.skip`/`#[ignore]` without explanation |
| `unwrap-no-error-test` | Warning | Rust `unwrap()` without error path testing |
| `low-test-ratio` | Warning | Test lines < 30% of source lines |
| `low-coverage` | Error | Coverage below threshold |

## Usage

```yaml
- uses: gpradofe/test-quality-linter@main
  with:
    language: auto          # auto, python, rust, typescript
    test-paths: tests/      # comma-separated
    source-paths: src/      # for ratio check
    coverage-file: coverage.lcov
    min-coverage: '90'
    min-assertions: '2'
    fail-on-warnings: 'false'
```

## Full CI Example

```yaml
name: CI
on: [push, pull_request]

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Run tests
        run: pytest --cov --cov-report=lcov
      - uses: gpradofe/test-quality-linter@main
        with:
          test-paths: tests/
          source-paths: src/
          coverage-file: coverage.lcov
```

## Development

```bash
# Run the linter's own tests
pip install pytest
pytest tests/ -v

# Run the linter locally
python scripts/lint-tests.py --test-paths tests/ --language python
```

## License

MIT
