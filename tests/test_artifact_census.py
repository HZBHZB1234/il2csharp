"""The artifact census must count what its legend says, and nothing else.

This tool is the measuring stick every artifact fix in rounds 198-200 is
judged by, so its own correctness is load-bearing: a pattern that
silently over-matches turns a real win into a fake one, and a pattern that
under-matches hides a regression. Each test pins one class against text
the emitter really produces, plus the near-miss that must NOT match.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

from artifact_census import census, compare  # noqa: E402


def _tree(tmp_path, files):
    for name, text in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8')
    return tmp_path


def test_counts_a_single_class(tmp_path):
    t = _tree(tmp_path, {'A.cs': 'void F() {\n    return num1 >> 8;\n}\n'})
    rep = census(t)
    assert rep['classes']['ret_shift_bool']['count'] == 1
    assert rep['classes']['ret_shift_bool']['files'] == 1


def test_shift_8_and_31_are_one_class_but_32_is_another(tmp_path):
    t = _tree(tmp_path, {'A.cs':
                         'return a >> 8;\n'
                         'return b >> 31;\n'
                         'return c >> 32;\n'})
    rep = census(t)
    assert rep['classes']['ret_shift_bool']['count'] == 2
    assert rep['classes']['ret_shift_32']['count'] == 1


def test_a_legitimate_shift_is_not_a_bool_spill(tmp_path):
    """`x >> 2` is ordinary bit math; only 8/31/32 are the artifact forms."""
    t = _tree(tmp_path, {'A.cs': 'int y = x >> 2;\nint z = x >> 16;\n'})
    rep = census(t)
    assert rep['classes']['ret_shift_bool']['count'] == 0
    assert rep['classes']['ret_shift_32']['count'] == 0


def test_out_arg_dropped_return_needs_the_amp_window(tmp_path):
    """A bare `return 0;` is ordinary code and must not be counted; the
    same line after a `TryGetValue(..., &tmp)` IS the artifact."""
    plain = _tree(tmp_path / 'plain', {'A.cs': 'void F() {\n    return 0;\n}\n'})
    assert census(plain)['classes']['out_arg_dropped_return']['count'] == 0

    buggy = _tree(tmp_path / 'buggy', {'A.cs':
                                       'object o = 0;\n'
                                       'd.TryGetValue(id, &o);\n'
                                       'return 0;\n'})
    assert census(buggy)['classes']['out_arg_dropped_return']['count'] == 1


def test_out_arg_window_stops_at_a_real_return(tmp_path):
    """The lookahead must not jump over an unrelated `return` to find one."""
    t = _tree(tmp_path, {'A.cs':
                         'd.TryGetValue(id, &o);\n'
                         'return o;\n'
                         'return 0;\n'})
    assert census(t)['classes']['out_arg_dropped_return']['count'] == 0


def test_float2_nan_is_exact(tmp_path):
    t = _tree(tmp_path, {'A.cs':
                         'x = a & (float2)(float.NaN, float.NaN);\n'
                         'y = (float2)(1f, 2f);\n'})
    rep = census(t)
    assert rep['classes']['float2_nan']['count'] == 1


def test_symbolic_classes_keep_a_histogram(tmp_path):
    t = _tree(tmp_path, {'A.cs':
                         'if (data_1895718c8 != 0) { }\n'
                         'if (data_1895718c8 != 0) { }\n'
                         'if (data_18956fe60 == 0) { }\n'})
    rep = census(t)
    e = rep['classes']['data_placeholder']
    assert e['count'] == 3
    assert e['distinct_symbols'] == 2
    assert e['top_symbols'][0] == {'symbol': '1895718c8', 'count': 2}


def test_class_init_spin_covers_both_null_and_zero(tmp_path):
    t = _tree(tmp_path, {'A.cs':
                         'while (data_1895718c8 == 0);\n'
                         'while (data_1895718c8 == null);\n'})
    assert census(t)['classes']['class_init_spin']['count'] == 2


def test_only_restricts_to_one_image_directory(tmp_path):
    t = _tree(tmp_path, {
        'Assembly-CSharp/A.cs': 'return a >> 8;\n',
        'mscorlib/B.cs': 'return b >> 8;\n',
    })
    assert census(t)['classes']['ret_shift_bool']['count'] == 2
    assert census(t, {'Assembly-CSharp'})['classes']['ret_shift_bool']['count'] == 1


def test_missing_tree_is_an_error_not_a_zero_report(tmp_path):
    with pytest.raises(SystemExit):
        census(tmp_path / 'nope')


def test_compare_normalises_for_tree_size(tmp_path, capsys):
    """A tree that grew must not read as a regression on raw counts alone."""
    before = {'kind': 'x', 'tree': 'a', 'only': None, 'files': 100, 'lines': 100,
              'classes': {'goto': {'count': 10, 'files': 5, 'meaning': ''}}}
    after = {'kind': 'x', 'tree': 'b', 'only': None, 'files': 200, 'lines': 200,
             'classes': {'goto': {'count': 20, 'files': 10, 'meaning': ''}}}
    pb, pa = tmp_path / 'b.json', tmp_path / 'a.json'
    pb.write_text(json.dumps(before), encoding='utf-8')
    pa.write_text(json.dumps(after), encoding='utf-8')
    rows = compare(pb, pa)
    row = next(r for r in rows if r['class'] == 'goto')
    assert row['delta'] == 10
    # same density in both trees -> per-1k delta is zero
    assert row['per_1k_delta'] == 0.0


def test_compare_reports_a_real_regression_negative(tmp_path):
    before = {'kind': 'x', 'tree': 'a', 'only': None, 'files': 100, 'lines': 100,
              'classes': {'goto': {'count': 10, 'files': 5, 'meaning': ''}}}
    after = {'kind': 'x', 'tree': 'b', 'only': None, 'files': 100, 'lines': 100,
             'classes': {'goto': {'count': 30, 'files': 9, 'meaning': ''}}}
    pb, pa = tmp_path / 'b.json', tmp_path / 'a.json'
    pb.write_text(json.dumps(before), encoding='utf-8')
    pa.write_text(json.dumps(after), encoding='utf-8')
    row = next(r for r in compare(pb, pa) if r['class'] == 'goto')
    assert row['delta'] == 20
    assert row['per_1k_delta'] == 200.0
    assert row['pct'] == 200.0
