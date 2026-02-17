#!/usr/bin/env python3
"""Tests for the test quality linter itself."""

import sys
import tempfile
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / 'scripts'))
from lint_tests import (
    Finding, LintResult, Severity,
    lint_python_file, lint_rust_file, lint_ts_file,
    parse_coverage, find_test_files, detect_language,
)


def _write_temp(content: str, suffix: str) -> Path:
    f = tempfile.NamedTemporaryFile(mode='w', suffix=suffix, delete=False, encoding='utf-8')
    f.write(textwrap.dedent(content))
    f.close()
    return Path(f.name)


# ──────────────────────────────────────────────
#  Python tests
# ──────────────────────────────────────────────

class TestPythonLinting:

    def test_detects_assert_true(self):
        p = _write_temp("""
            def test_something():
                assert True
        """, '.py')
        findings = lint_python_file(p, 2)
        errors = [f for f in findings if f.severity == Severity.ERROR and f.rule == 'tautological']
        assert len(errors) >= 1, f"Expected tautological error, got {findings}"
        assert 'assert True' in errors[0].message

    def test_detects_assert_not_false(self):
        p = _write_temp("""
            def test_something():
                assert not False
        """, '.py')
        findings = lint_python_file(p, 2)
        taut = [f for f in findings if f.rule == 'tautological']
        assert len(taut) >= 1

    def test_detects_literal_eq_literal(self):
        p = _write_temp("""
            def test_something():
                assert 1 == 1
        """, '.py')
        findings = lint_python_file(p, 2)
        taut = [f for f in findings if f.rule == 'tautological']
        assert len(taut) >= 1

    def test_detects_assertEqual_true_true(self):
        p = _write_temp("""
            def test_something(self):
                self.assertEqual(True, True)
        """, '.py')
        findings = lint_python_file(p, 2)
        taut = [f for f in findings if f.rule == 'tautological']
        assert len(taut) >= 1

    def test_detects_assertTrue_true(self):
        p = _write_temp("""
            def test_something(self):
                self.assertTrue(True)
        """, '.py')
        findings = lint_python_file(p, 2)
        taut = [f for f in findings if f.rule == 'tautological']
        assert len(taut) >= 1

    def test_detects_empty_test(self):
        p = _write_temp("""
            def test_empty():
                pass
        """, '.py')
        findings = lint_python_file(p, 2)
        empty = [f for f in findings if f.rule == 'empty-test']
        assert len(empty) >= 1, f"Expected empty-test, got {findings}"

    def test_detects_no_assertions(self):
        p = _write_temp("""
            def test_no_assert():
                x = 1 + 1
                print(x)
        """, '.py')
        findings = lint_python_file(p, 2)
        no_assert = [f for f in findings if f.rule == 'no-assertions']
        assert len(no_assert) >= 1

    def test_detects_except_pass(self):
        p = _write_temp("""
            def test_swallow():
                try:
                    something()
                except:
                    pass
                assert True
        """, '.py')
        findings = lint_python_file(p, 2)
        ep = [f for f in findings if f.rule == 'except-pass']
        assert len(ep) >= 1

    def test_detects_weak_is_not_none(self):
        p = _write_temp("""
            def test_weak():
                assert result is not None
        """, '.py')
        findings = lint_python_file(p, 2)
        weak = [f for f in findings if f.rule == 'weak-assertion']
        assert len(weak) >= 1

    def test_clean_test_passes(self):
        p = _write_temp("""
            def test_good():
                result = compute(42)
                assert result == 84
                assert isinstance(result, int)
        """, '.py')
        findings = lint_python_file(p, 2)
        errors = [f for f in findings if f.severity == Severity.ERROR]
        assert len(errors) == 0, f"Clean test should have no errors: {errors}"


# ──────────────────────────────────────────────
#  Rust tests
# ──────────────────────────────────────────────

class TestRustLinting:

    def test_detects_assert_true(self):
        p = _write_temp("""
            #[test]
            fn test_bad() {
                assert!(true);
            }
        """, '.rs')
        findings = lint_rust_file(p, 2)
        taut = [f for f in findings if f.rule == 'tautological']
        assert len(taut) >= 1

    def test_detects_assert_eq_literal(self):
        p = _write_temp("""
            #[test]
            fn test_bad() {
                assert_eq!(1, 1);
            }
        """, '.rs')
        findings = lint_rust_file(p, 2)
        taut = [f for f in findings if f.rule == 'tautological']
        assert len(taut) >= 1

    def test_detects_empty_test(self):
        p = _write_temp("""
            #[test]
            fn test_empty() {
            }
        """, '.rs')
        findings = lint_rust_file(p, 2)
        empty = [f for f in findings if f.rule == 'empty-test']
        assert len(empty) >= 1

    def test_detects_no_assertions(self):
        p = _write_temp("""
            #[test]
            fn test_no_assert() {
                let x = 1 + 1;
                println!("{}", x);
            }
        """, '.rs')
        findings = lint_rust_file(p, 2)
        no_assert = [f for f in findings if f.rule == 'no-assertions']
        assert len(no_assert) >= 1

    def test_detects_ignore_no_reason(self):
        p = _write_temp("""
            #[ignore]
            #[test]
            fn test_ignored() {
                assert!(true);
            }
        """, '.rs')
        findings = lint_rust_file(p, 2)
        ignore = [f for f in findings if f.rule == 'ignore-no-reason']
        assert len(ignore) >= 1

    def test_clean_test_passes(self):
        p = _write_temp("""
            #[test]
            fn test_good() {
                let result = compute(42);
                assert_eq!(result, 84);
                assert!(result > 0);
            }
        """, '.rs')
        findings = lint_rust_file(p, 2)
        errors = [f for f in findings if f.severity == Severity.ERROR]
        assert len(errors) == 0


# ──────────────────────────────────────────────
#  TypeScript/JavaScript tests
# ──────────────────────────────────────────────

class TestTSLinting:

    def test_detects_expect_true_to_be_true(self):
        p = _write_temp("""
            it('bad test', () => {
                expect(true).toBe(true);
            });
        """, '.test.ts')
        findings = lint_ts_file(p, 2)
        taut = [f for f in findings if f.rule == 'tautological']
        assert len(taut) >= 1

    def test_detects_expect_true_toBeTruthy(self):
        p = _write_temp("""
            it('bad test', () => {
                expect(true).toBeTruthy();
            });
        """, '.test.ts')
        findings = lint_ts_file(p, 2)
        taut = [f for f in findings if f.rule == 'tautological']
        assert len(taut) >= 1

    def test_detects_empty_test(self):
        p = _write_temp("""
            it('empty test', () => {
            });
        """, '.test.ts')
        findings = lint_ts_file(p, 2)
        empty = [f for f in findings if f.rule == 'empty-test']
        assert len(empty) >= 1

    def test_detects_no_assertions(self):
        p = _write_temp("""
            it('no assert test', () => {
                const x = 1 + 1;
                console.log(x);
            });
        """, '.test.ts')
        findings = lint_ts_file(p, 2)
        no_assert = [f for f in findings if f.rule == 'no-assertions']
        assert len(no_assert) >= 1

    def test_detects_toBeDefined_only(self):
        p = _write_temp("""
            it('weak test', () => {
                expect(result).toBeDefined();
            });
        """, '.test.ts')
        findings = lint_ts_file(p, 2)
        weak = [f for f in findings if f.rule == 'weak-assertion']
        assert len(weak) >= 1

    def test_detects_toEqual_empty(self):
        p = _write_temp("""
            it('empty equal', () => {
                expect(result).toEqual({});
                expect(other).toEqual([]);
            });
        """, '.test.ts')
        findings = lint_ts_file(p, 2)
        taut = [f for f in findings if f.rule == 'tautological']
        assert len(taut) >= 2

    def test_clean_test_passes(self):
        p = _write_temp("""
            it('good test', () => {
                const result = compute(42);
                expect(result).toBe(84);
                expect(typeof result).toBe('number');
            });
        """, '.test.ts')
        findings = lint_ts_file(p, 2)
        errors = [f for f in findings if f.severity == Severity.ERROR]
        assert len(errors) == 0


# ──────────────────────────────────────────────
#  Coverage parsing tests
# ──────────────────────────────────────────────

class TestCoverageParsing:

    def test_parse_lcov(self):
        p = _write_temp("""
            TN:
            SF:src/main.py
            LF:100
            LH:85
            end_of_record
        """, '.lcov')
        result = parse_coverage(str(p))
        assert result is not None
        assert abs(result - 85.0) < 0.1

    def test_parse_json_jest(self):
        p = _write_temp('{"total":{"lines":{"total":100,"covered":92,"pct":92}}}', '.json')
        result = parse_coverage(str(p))
        assert result is not None
        assert abs(result - 92.0) < 0.1

    def test_nonexistent_file(self):
        result = parse_coverage('/nonexistent/file.lcov')
        assert result is None


# ──────────────────────────────────────────────
#  Utility tests
# ──────────────────────────────────────────────

class TestUtils:

    def test_detect_language(self):
        assert detect_language(Path('test_foo.py')) == 'python'
        assert detect_language(Path('test_foo.rs')) == 'rust'
        assert detect_language(Path('test_foo.test.ts')) == 'typescript'
        assert detect_language(Path('test_foo.spec.js')) == 'typescript'

    def test_lint_result_counts(self):
        r = LintResult()
        r.findings.append(Finding('f', 1, Severity.ERROR, 'r', 'm'))
        r.findings.append(Finding('f', 2, Severity.WARNING, 'r', 'm'))
        r.findings.append(Finding('f', 3, Severity.ERROR, 'r', 'm'))
        assert r.errors == 2
        assert r.warnings == 1


if __name__ == '__main__':
    import pytest
    pytest.main([__file__, '-v'])
