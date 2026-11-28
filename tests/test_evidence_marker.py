"""Report-dependent tests are explicitly marked, not silently skipped.

`validation_reports/` is local-only evidence.  ~40 test modules read it at
import time; on a clean checkout conftest drops them from collection.  The
`evidence` marker makes that dependency explicit so `-m "not evidence"` gives
a portable suite that is honest about what it actually verifies.
"""

import inspect
from pathlib import Path

import conftest


ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests'


def _report_dependent_modules():
    return sorted(
        p for p in TESTS.glob('test_*.py')
        if 'validation_reports' in p.read_text(encoding='utf-8', errors='ignore'))


def test_report_dependent_modules_are_explicitly_marked():
    modules = _report_dependent_modules()
    assert len(modules) >= 30, 'expected the known local-only evidence modules'
    # conftest marks each collected item from these modules; assert the wiring
    # is present rather than depending on a full pytest collection here.
    src = inspect.getsource(conftest.pytest_collection_modifyitems)
    assert 'pytest.mark.evidence' in src
    assert '_reads_reports(module_path)' in src


def test_marker_is_registered_for_strict_marker_mode():
    ini = (ROOT / 'pytest.ini').read_text(encoding='utf-8')
    assert 'evidence:' in ini
    doc = (ROOT / 'docs' / 'regenerating-reports.md').read_text(encoding='utf-8')
    assert 'evidence' in doc
