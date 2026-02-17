#!/usr/bin/env python3
"""Test Quality Linter — detect garbage tests across Python, Rust, TypeScript/JavaScript."""

import argparse
import glob
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional


class Severity(Enum):
    ERROR = "error"
    WARNING = "warning"


@dataclass
class Finding:
    file: str
    line: int
    severity: Severity
    rule: str
    message: str


@dataclass
class LintResult:
    findings: list[Finding] = field(default_factory=list)
    test_count: int = 0
    test_lines: int = 0
    source_lines: int = 0

    @property
    def errors(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.ERROR)

    @property
    def warnings(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.WARNING)


# ──────────────────────────────────────────────
#  Pattern definitions
# ──────────────────────────────────────────────

# Python garbage patterns
PY_TAUTOLOGICAL = [
    (r'^\s*assert\s+True\s*$', 'assert True'),
    (r'^\s*assert\s+not\s+False\s*$', 'assert not False'),
    (r'^\s*assert\s+(\d+)\s*==\s*\1\s*$', 'literal == literal'),
    (r'^\s*assert\s+(["\'])(.+?)\1\s*==\s*\1\2\1\s*$', 'string literal == same string literal'),
    (r'^\s*assert\s+True\s*==\s*True', 'assert True == True'),
    (r'^\s*assert\s+False\s*==\s*False', 'assert False == False'),
]

PY_UNITTEST_TAUTOLOGICAL = [
    (r'self\.assertEqual\(\s*True\s*,\s*True\s*\)', 'assertEqual(True, True)'),
    (r'self\.assertEqual\(\s*False\s*,\s*False\s*\)', 'assertEqual(False, False)'),
    (r'self\.assertEqual\(\s*(\d+)\s*,\s*\1\s*\)', 'assertEqual(literal, same literal)'),
    (r'self\.assertEqual\(\s*(["\'])(.+?)\1\s*,\s*\1\2\1\s*\)', 'assertEqual(string, same string)'),
    (r'self\.assertTrue\(\s*True\s*\)', 'assertTrue(True)'),
    (r'self\.assertFalse\(\s*False\s*\)', 'assertFalse(False)'),
]

PY_EXCEPT_PASS = re.compile(r'^\s*except\s*(?:\w+\s*)?:\s*$')
PY_PASS_LINE = re.compile(r'^\s*pass\s*$')
PY_COMMENT_LINE = re.compile(r'^\s*#')
PY_ASSERT_PATTERN = re.compile(r'^\s*(assert\b|self\.assert|pytest\.raises)')
PY_IS_NOT_NONE = re.compile(r'^\s*assert\s+\w+\s+is\s+not\s+None\s*$')
PY_MOCK_SETUP = re.compile(r'^\s*(@mock\.patch|mock\.patch|@patch|with\s+mock\.patch|with\s+patch|MagicMock|Mock\()')
PY_MOCK_ASSERT = re.compile(r'\.(assert_called|assert_called_once|assert_called_with|assert_any_call|assert_not_called|call_count)')

# Rust garbage patterns
RS_TAUTOLOGICAL = [
    (r'assert!\(\s*true\s*\)', 'assert!(true)'),
    (r'assert!\(\s*1\s*==\s*1\s*\)', 'assert!(1 == 1)'),
    (r'assert_eq!\(\s*(\d+)\s*,\s*\1\s*\)', 'assert_eq!(literal, same literal)'),
    (r'assert_eq!\(\s*"([^"]+)"\s*,\s*"\1"\s*\)', 'assert_eq!(string, same string)'),
    (r"assert_eq!\(\s*'([^']+)'\s*,\s*'\1'\s*\)", 'assert_eq!(char, same char)'),
]

RS_ASSERT_PATTERN = re.compile(r'(assert!|assert_eq!|assert_ne!|panic!|#\[should_panic\])')
RS_IGNORE_NO_REASON = re.compile(r'#\[ignore\]\s*$')
RS_UNWRAP = re.compile(r'\.unwrap\(\)')

# TypeScript/JavaScript garbage patterns
TS_TAUTOLOGICAL = [
    (r'expect\(\s*true\s*\)\.toBe\(\s*true\s*\)', 'expect(true).toBe(true)'),
    (r'expect\(\s*false\s*\)\.toBe\(\s*false\s*\)', 'expect(false).toBe(false)'),
    (r'expect\(\s*(\d+)\s*\)\.toBe\(\s*\1\s*\)', 'expect(literal).toBe(same literal)'),
    (r'expect\(\s*(["\'])(.+?)\1\s*\)\.toBe\(\s*\1\2\1\s*\)', 'expect(string).toBe(same string)'),
    (r'expect\(\s*true\s*\)\.toBeTruthy\(\s*\)', 'expect(true).toBeTruthy()'),
    (r'expect\(\s*1\s*\)\.toBeTruthy\(\s*\)', 'expect(1).toBeTruthy()'),
    (r'\.toEqual\(\s*\{\s*\}\s*\)', '.toEqual({}) — empty object'),
    (r'\.toEqual\(\s*\[\s*\]\s*\)', '.toEqual([]) — empty array'),
]

TS_EXPECT_PATTERN = re.compile(r'(expect\(|assert\.|assert\()')
TS_SKIP_NO_COMMENT = re.compile(r'(test\.skip|it\.skip|xit|xdescribe)\s*\(')


# ──────────────────────────────────────────────
#  File discovery
# ──────────────────────────────────────────────

def find_test_files(paths: list[str], language: str) -> list[Path]:
    """Find test files for the given language."""
    patterns = {
        'python': ['**/test_*.py', '**/*_test.py', '**/tests.py', '**/tests/**/*.py'],
        'rust': ['**/tests/**/*.rs', '**/tests.rs', '**/*_test.rs'],
        'typescript': ['**/*.test.ts', '**/*.test.tsx', '**/*.spec.ts', '**/*.spec.tsx',
                       '**/*.test.js', '**/*.test.jsx', '**/*.spec.js', '**/*.spec.jsx',
                       '**/__tests__/**/*.ts', '**/__tests__/**/*.tsx',
                       '**/__tests__/**/*.js', '**/__tests__/**/*.jsx'],
    }

    if language == 'auto':
        langs = list(patterns.keys())
    else:
        langs = [language]

    files = []
    search_paths = paths or ['.']
    for sp in search_paths:
        for lang in langs:
            for pat in patterns[lang]:
                files.extend(Path(sp).glob(pat))

    # Deduplicate and filter node_modules/target
    seen = set()
    result = []
    for f in files:
        resolved = f.resolve()
        parts_str = str(resolved)
        if resolved not in seen and 'node_modules' not in parts_str and '/target/' not in parts_str and '\\target\\' not in parts_str:
            seen.add(resolved)
            result.append(f)
    return sorted(result)


def find_source_files(paths: list[str], language: str) -> list[Path]:
    """Find source (non-test) files."""
    patterns = {
        'python': ['**/*.py'],
        'rust': ['**/*.rs'],
        'typescript': ['**/*.ts', '**/*.tsx', '**/*.js', '**/*.jsx'],
    }

    if language == 'auto':
        langs = list(patterns.keys())
    else:
        langs = [language]

    files = []
    search_paths = paths or ['.']
    for sp in search_paths:
        for lang in langs:
            for pat in patterns[lang]:
                files.extend(Path(sp).glob(pat))

    # Filter out test files and node_modules/target
    test_indicators = ['test_', '_test.', '.test.', '.spec.', '__tests__', '/tests/']
    result = []
    seen = set()
    for f in files:
        resolved = f.resolve()
        fname = str(resolved).replace('\\', '/')
        if resolved in seen:
            continue
        seen.add(resolved)
        if 'node_modules' in fname or '/target/' in fname:
            continue
        if any(ind in fname.lower() for ind in test_indicators):
            continue
        result.append(f)
    return sorted(result)


def detect_language(filepath: Path) -> str:
    ext = filepath.suffix.lower()
    if ext == '.py':
        return 'python'
    elif ext == '.rs':
        return 'rust'
    elif ext in ('.ts', '.tsx', '.js', '.jsx'):
        return 'typescript'
    return 'unknown'


# ──────────────────────────────────────────────
#  Python linting
# ──────────────────────────────────────────────

def lint_python_file(filepath: Path, min_assertions: int) -> list[Finding]:
    findings = []
    lines = filepath.read_text(encoding='utf-8', errors='replace').splitlines()
    fname = str(filepath)

    in_test_func = False
    test_func_start = 0
    test_func_name = ""
    test_func_lines = []
    assertion_count = 0
    mock_lines = 0
    total_test_lines = 0
    has_mock_assert = False
    has_except_pass = False

    def flush_test():
        nonlocal assertion_count, mock_lines, total_test_lines, has_mock_assert, has_except_pass
        if not test_func_name:
            return

        # Check empty test (only pass/comments/blank)
        meaningful = [l for l in test_func_lines if l.strip() and not PY_COMMENT_LINE.match(l) and not PY_PASS_LINE.match(l)]
        if not meaningful:
            findings.append(Finding(fname, test_func_start, Severity.ERROR, 'empty-test',
                                    f'Test `{test_func_name}` is empty (only pass/comments)'))

        # Check no assertions
        elif assertion_count == 0:
            findings.append(Finding(fname, test_func_start, Severity.ERROR, 'no-assertions',
                                    f'Test `{test_func_name}` has no assertions'))

        # Check too few assertions
        elif assertion_count < min_assertions:
            findings.append(Finding(fname, test_func_start, Severity.WARNING, 'few-assertions',
                                    f'Test `{test_func_name}` has only {assertion_count} assertion(s) (min: {min_assertions})'))

        # Check mock-heavy without mock assertions
        if total_test_lines > 0 and mock_lines / max(total_test_lines, 1) > 0.8:
            findings.append(Finding(fname, test_func_start, Severity.WARNING, 'mock-heavy',
                                    f'Test `{test_func_name}` is >80% mock setup'))

        if mock_lines > 0 and not has_mock_assert:
            findings.append(Finding(fname, test_func_start, Severity.WARNING, 'mock-no-verify',
                                    f'Test `{test_func_name}` uses mocks but never verifies mock calls'))

        assertion_count = 0
        mock_lines = 0
        total_test_lines = 0
        has_mock_assert = False
        has_except_pass = False

    for i, line in enumerate(lines, 1):
        # Detect test function start
        m = re.match(r'^(\s*)def\s+(test_\w+)\s*\(', line)
        if m:
            flush_test()
            in_test_func = True
            test_func_start = i
            test_func_name = m.group(2)
            test_func_lines = []
            test_indent = len(m.group(1))
            assertion_count = 0
            mock_lines = 0
            total_test_lines = 0
            has_mock_assert = False
            has_except_pass = False
            continue

        if in_test_func:
            # Check if we left the function (non-empty line with same or less indent)
            if line.strip() and not line.startswith(' ' * (test_indent + 1)):
                m2 = re.match(r'^(\s*)\S', line)
                if m2 and len(m2.group(1)) <= test_indent:
                    flush_test()
                    in_test_func = False
                    # Re-check if this line starts a new test
                    m3 = re.match(r'^(\s*)def\s+(test_\w+)\s*\(', line)
                    if m3:
                        in_test_func = True
                        test_func_start = i
                        test_func_name = m3.group(2)
                        test_func_lines = []
                        test_indent = len(m3.group(1))
                        assertion_count = 0
                        mock_lines = 0
                        total_test_lines = 0
                        has_mock_assert = False
                    continue

            test_func_lines.append(line)
            total_test_lines += 1

            if PY_ASSERT_PATTERN.search(line):
                assertion_count += 1
            if PY_MOCK_SETUP.search(line):
                mock_lines += 1
            if PY_MOCK_ASSERT.search(line):
                has_mock_assert = True

        # Tautological assertions (check all lines in test files)
        for pat, desc in PY_TAUTOLOGICAL:
            if re.search(pat, line):
                findings.append(Finding(fname, i, Severity.ERROR, 'tautological', f'Tautological assertion: {desc}'))

        for pat, desc in PY_UNITTEST_TAUTOLOGICAL:
            if re.search(pat, line):
                findings.append(Finding(fname, i, Severity.ERROR, 'tautological', f'Tautological assertion: {desc}'))

        # assert x is not None as only check (warning)
        if PY_IS_NOT_NONE.match(line):
            findings.append(Finding(fname, i, Severity.WARNING, 'weak-assertion',
                                    'assert x is not None alone is a weak assertion'))

        # except: pass
        if PY_EXCEPT_PASS.match(line):
            next_line = lines[i] if i < len(lines) else ''
            if PY_PASS_LINE.match(next_line):
                findings.append(Finding(fname, i, Severity.ERROR, 'except-pass',
                                        'except: pass swallows errors in test'))

    # Flush last test
    if in_test_func:
        flush_test()

    return findings


# ──────────────────────────────────────────────
#  Rust linting
# ──────────────────────────────────────────────

def lint_rust_file(filepath: Path, min_assertions: int) -> list[Finding]:
    findings = []
    lines = filepath.read_text(encoding='utf-8', errors='replace').splitlines()
    fname = str(filepath)

    i = 0
    while i < len(lines):
        line = lines[i]

        # Tautological assertions
        for pat, desc in RS_TAUTOLOGICAL:
            if re.search(pat, line):
                findings.append(Finding(fname, i + 1, Severity.ERROR, 'tautological', f'Tautological assertion: {desc}'))

        # #[ignore] without explanation
        if RS_IGNORE_NO_REASON.search(line.strip()):
            # Check if next non-empty line or same line has a comment
            has_reason = '//' in line
            if not has_reason and i > 0:
                prev = lines[i - 1].strip()
                has_reason = prev.startswith('//')
            if not has_reason:
                findings.append(Finding(fname, i + 1, Severity.WARNING, 'ignore-no-reason',
                                        '#[ignore] without explanation comment'))

        # Detect #[test] functions
        if '#[test]' in line:
            # Find the fn declaration
            j = i + 1
            while j < len(lines) and 'fn ' not in lines[j]:
                j += 1
                if j - i > 5:
                    break
            if j < len(lines) and 'fn ' in lines[j]:
                fn_match = re.search(r'fn\s+(\w+)', lines[j])
                fn_name = fn_match.group(1) if fn_match else 'unknown'
                fn_start = j + 1

                # Find function body (count braces)
                brace_count = 0
                fn_lines = []
                k = j
                started = False
                while k < len(lines):
                    brace_count += lines[k].count('{') - lines[k].count('}')
                    if '{' in lines[k]:
                        started = True
                    if started:
                        fn_lines.append(lines[k])
                    if started and brace_count <= 0:
                        break
                    k += 1

                fn_body = '\n'.join(fn_lines)
                assert_count = len(RS_ASSERT_PATTERN.findall(fn_body))

                # Empty test — exclude the fn declaration line and braces
                body_meaningful = [l for l in fn_lines[1:] if l.strip() and l.strip() not in ('{', '}', '{}')]
                if not body_meaningful:
                    findings.append(Finding(fname, fn_start, Severity.ERROR, 'empty-test',
                                            f'Test `{fn_name}` is empty'))
                elif assert_count == 0:
                    findings.append(Finding(fname, fn_start, Severity.ERROR, 'no-assertions',
                                            f'Test `{fn_name}` has no assert macros'))
                elif assert_count < min_assertions:
                    findings.append(Finding(fname, fn_start, Severity.WARNING, 'few-assertions',
                                            f'Test `{fn_name}` has only {assert_count} assertion(s) (min: {min_assertions})'))

                # unwrap without error path testing (warning)
                if RS_UNWRAP.search(fn_body) and 'should_panic' not in fn_body and 'Err' not in fn_body:
                    findings.append(Finding(fname, fn_start, Severity.WARNING, 'unwrap-no-error-test',
                                            f'Test `{fn_name}` uses unwrap() but never tests error paths'))

        i += 1

    return findings


# ──────────────────────────────────────────────
#  TypeScript/JavaScript linting
# ──────────────────────────────────────────────

def lint_ts_file(filepath: Path, min_assertions: int) -> list[Finding]:
    findings = []
    lines = filepath.read_text(encoding='utf-8', errors='replace').splitlines()
    fname = str(filepath)

    for i, line in enumerate(lines, 1):
        # Tautological
        for pat, desc in TS_TAUTOLOGICAL:
            if re.search(pat, line):
                findings.append(Finding(fname, i, Severity.ERROR, 'tautological', f'Tautological assertion: {desc}'))

        # test.skip without comment
        if TS_SKIP_NO_COMMENT.search(line):
            has_comment = '//' in line or '/*' in line
            prev_line = lines[i - 2].strip() if i >= 2 else ''
            if not has_comment and not prev_line.startswith('//') and not prev_line.startswith('/*'):
                findings.append(Finding(fname, i, Severity.WARNING, 'skip-no-comment',
                                        'test.skip/it.skip without explanation comment'))

    # Parse test blocks for assertion counts
    content = '\n'.join(lines)

    # Find it()/test() blocks — simplified heuristic
    test_block_pattern = re.compile(r'(?:it|test)\s*\(\s*[\'"`](.+?)[\'"`]')
    for m in test_block_pattern.finditer(content):
        test_name = m.group(1)
        start_pos = m.start()
        line_no = content[:start_pos].count('\n') + 1

        # Find the block body (find matching braces after arrow/function)
        rest = content[m.end():]
        brace_start = rest.find('{')
        if brace_start == -1:
            continue

        brace_count = 0
        block_end = brace_start
        for ci, ch in enumerate(rest[brace_start:], brace_start):
            if ch == '{':
                brace_count += 1
            elif ch == '}':
                brace_count -= 1
                if brace_count <= 0:
                    block_end = ci
                    break

        block = rest[brace_start:block_end + 1]
        expect_count = len(re.findall(r'expect\s*\(', block))

        if not block.strip().strip('{}').strip():
            findings.append(Finding(fname, line_no, Severity.ERROR, 'empty-test',
                                    f'Test "{test_name}" is empty'))
        elif expect_count == 0:
            findings.append(Finding(fname, line_no, Severity.ERROR, 'no-assertions',
                                    f'Test "{test_name}" has no expect/assert'))
        elif expect_count < min_assertions:
            findings.append(Finding(fname, line_no, Severity.WARNING, 'few-assertions',
                                    f'Test "{test_name}" has only {expect_count} assertion(s) (min: {min_assertions})'))

        # toBeDefined as only assertion
        if expect_count == 1 and '.toBeDefined()' in block:
            findings.append(Finding(fname, line_no, Severity.WARNING, 'weak-assertion',
                                    f'Test "{test_name}" only uses .toBeDefined() — too weak alone'))

    return findings


# ──────────────────────────────────────────────
#  Coverage parsing
# ──────────────────────────────────────────────

def parse_coverage(coverage_file: str) -> Optional[float]:
    """Parse coverage from lcov, cobertura XML, or Jest JSON."""
    path = Path(coverage_file)
    if not path.exists():
        return None

    content = path.read_text(encoding='utf-8', errors='replace')

    # Try lcov
    if 'end_of_record' in content.lower() or content.startswith('TN:'):
        lines_found = 0
        lines_hit = 0
        for line in content.splitlines():
            if line.startswith('LF:'):
                lines_found += int(line[3:])
            elif line.startswith('LH:'):
                lines_hit += int(line[3:])
        if lines_found > 0:
            return (lines_hit / lines_found) * 100
        return None

    # Try cobertura XML
    if '<?xml' in content[:200] or '<coverage' in content[:500]:
        try:
            tree = ET.fromstring(content)
            rate = tree.get('line-rate') or tree.get('branch-rate')
            if rate:
                return float(rate) * 100
        except ET.ParseError:
            pass

    # Try JSON (Jest coverage-summary)
    try:
        data = json.loads(content)
        if 'total' in data:
            total = data['total']
            if 'lines' in total:
                return total['lines'].get('pct', 0)
            elif 'statements' in total:
                return total['statements'].get('pct', 0)
    except (json.JSONDecodeError, KeyError):
        pass

    return None


# ──────────────────────────────────────────────
#  Line counting
# ──────────────────────────────────────────────

def count_lines(files: list[Path]) -> int:
    total = 0
    for f in files:
        try:
            total += len(f.read_text(encoding='utf-8', errors='replace').splitlines())
        except (OSError, IOError):
            pass
    return total


# ──────────────────────────────────────────────
#  Main orchestration
# ──────────────────────────────────────────────

def lint_file(filepath: Path, min_assertions: int) -> list[Finding]:
    lang = detect_language(filepath)
    if lang == 'python':
        return lint_python_file(filepath, min_assertions)
    elif lang == 'rust':
        return lint_rust_file(filepath, min_assertions)
    elif lang == 'typescript':
        return lint_ts_file(filepath, min_assertions)
    return []


def run(args: argparse.Namespace) -> LintResult:
    result = LintResult()
    min_assertions = int(args.min_assertions)

    # Discover test files
    test_paths = [p.strip() for p in args.test_paths.split(',') if p.strip()] if args.test_paths else []
    source_paths = [p.strip() for p in args.source_paths.split(',') if p.strip()] if args.source_paths else []

    test_files = find_test_files(test_paths, args.language)
    if not test_files:
        print("No test files found.")
        return result

    # Lint each file
    for tf in test_files:
        findings = lint_file(tf, min_assertions)
        result.findings.extend(findings)

    # Test-to-code ratio
    if source_paths:
        source_files = find_source_files(source_paths, args.language)
        result.test_lines = count_lines(test_files)
        result.source_lines = count_lines(source_files)

        if result.source_lines > 0:
            ratio = result.test_lines / result.source_lines
            if ratio < 0.3:
                result.findings.append(Finding(
                    '.', 0, Severity.WARNING, 'low-test-ratio',
                    f'Test-to-code ratio is {ratio:.1%} (test: {result.test_lines} lines, source: {result.source_lines} lines). '
                    f'Recommended: ≥30%'
                ))

    # Coverage check
    if args.coverage_file:
        coverage = parse_coverage(args.coverage_file)
        if coverage is not None:
            min_cov = float(args.min_coverage)
            if coverage < min_cov:
                result.findings.append(Finding(
                    args.coverage_file, 0, Severity.ERROR, 'low-coverage',
                    f'Coverage is {coverage:.1f}% (minimum: {min_cov}%)'
                ))
        else:
            result.findings.append(Finding(
                args.coverage_file, 0, Severity.WARNING, 'coverage-parse-error',
                'Could not parse coverage file'
            ))

    result.test_count = len(test_files)
    return result


def emit_annotations(result: LintResult):
    """Emit GitHub Actions annotations."""
    for f in result.findings:
        level = 'error' if f.severity == Severity.ERROR else 'warning'
        if f.line > 0:
            print(f'::{level} file={f.file},line={f.line}::[{f.rule}] {f.message}')
        else:
            print(f'::{level}::[{f.rule}] {f.message}')


def generate_summary(result: LintResult) -> str:
    """Generate markdown summary."""
    lines = ['<!-- test-quality-linter -->', '## 🧪 Test Quality Linter Report\n']

    if result.errors == 0 and result.warnings == 0:
        lines.append('✅ **All tests passed quality checks!**\n')
    else:
        if result.errors > 0:
            lines.append(f'❌ **{result.errors} error(s)** found\n')
        if result.warnings > 0:
            lines.append(f'⚠️ **{result.warnings} warning(s)** found\n')

    lines.append(f'📁 Scanned **{result.test_count}** test file(s)\n')

    if result.source_lines > 0:
        ratio = result.test_lines / result.source_lines if result.source_lines else 0
        lines.append(f'📊 Test-to-code ratio: **{ratio:.1%}** ({result.test_lines} test lines / {result.source_lines} source lines)\n')

    if result.findings:
        lines.append('\n### Findings\n')
        lines.append('| Severity | File | Line | Rule | Message |')
        lines.append('|----------|------|------|------|---------|')
        for f in result.findings[:50]:  # Cap at 50
            sev = '❌' if f.severity == Severity.ERROR else '⚠️'
            line_str = str(f.line) if f.line > 0 else '-'
            lines.append(f'| {sev} | `{f.file}` | {line_str} | `{f.rule}` | {f.message} |')

        if len(result.findings) > 50:
            lines.append(f'\n*...and {len(result.findings) - 50} more findings*\n')

    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description='Test Quality Linter')
    parser.add_argument('--language', default='auto')
    parser.add_argument('--test-paths', default='')
    parser.add_argument('--source-paths', default='')
    parser.add_argument('--coverage-file', default='')
    parser.add_argument('--min-coverage', default='90')
    parser.add_argument('--min-assertions', default='2')
    parser.add_argument('--fail-on-warnings', action='store_true')
    parser.add_argument('--output-file', default='', help='Write summary to file')
    args = parser.parse_args()

    result = run(args)

    # Emit GH annotations
    emit_annotations(result)

    # Generate summary
    summary = generate_summary(result)
    print(summary)

    # Write summary to file for PR comment
    summary_file = args.output_file or os.environ.get('RUNNER_TEMP', '/tmp') + '/test-lint-summary.md'
    Path(summary_file).parent.mkdir(parents=True, exist_ok=True)
    Path(summary_file).write_text(summary)

    # Set outputs for GitHub Actions
    gh_output = os.environ.get('GITHUB_OUTPUT', '')
    if gh_output:
        with open(gh_output, 'a') as f:
            f.write(f'errors={result.errors}\n')
            f.write(f'warnings={result.warnings}\n')
            f.write(f'summary<<EOF\n{summary}\nEOF\n')

    # Exit code
    if result.errors > 0:
        sys.exit(1)
    if args.fail_on_warnings and result.warnings > 0:
        sys.exit(1)
    sys.exit(0)


if __name__ == '__main__':
    main()
