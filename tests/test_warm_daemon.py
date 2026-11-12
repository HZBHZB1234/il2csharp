"""Portable tests for tools/il2cs_warm.py (no game fixture needed).

The warm daemon exists to stop paying a ~95s cold load per question.  These
tests cover everything that does not need a real binary: the execution
envelope, the EH-proof cache identity, the transport naming rules, and the
two private il2cpp attributes the daemon depends on.

The real-fixture determinism gates live in ``test_game_warm_daemon.py``.
"""
import json
import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))

import il2cs_warm as W  # noqa: E402


# ---------------------------------------------------------------- envelope

def test_run_python_returns_last_expression():
    result = W.run_python({}, 'x = 41\nx + 1')
    assert result['ok'] is True
    assert result['value'] == '42'
    assert result['stdout'] == ''


def test_run_python_captures_stdout_and_stderr():
    result = W.run_python({}, "import sys\nprint('out')\nprint('err', file=sys.stderr)")
    assert result['ok'] is True
    assert result['stdout'] == 'out\nerr\n'


def test_run_python_does_not_echo_none():
    """A `print()` tail must not append a spurious `None`."""
    result = W.run_python({}, "print('only this')")
    assert result['ok'] is True
    assert result['stdout'] == 'only this\n'
    assert result['value'] is None


def test_run_python_reports_exceptions_without_raising():
    result = W.run_python({}, '1 / 0')
    assert result['ok'] is False
    assert result['error']['kind'] == 'ZeroDivisionError'
    assert 'traceback' in result


def test_run_python_reports_syntax_errors_as_data():
    result = W.run_python({}, 'def (')
    assert result['ok'] is False
    assert result['error']['kind'] == 'syntax'


def test_run_python_survives_system_exit():
    """sys.exit() must end the call, never the daemon."""
    result = W.run_python({}, 'raise SystemExit(3)')
    assert result['ok'] is False
    assert result['error']['kind'] == 'exit'
    assert 'SystemExit(3)' in result['error']['message']


def test_run_python_truncates_large_stdout():
    result = W.run_python({}, "print('A' * 5000)", stdout_limit=100)
    assert result['ok'] is True
    assert result['truncated'] is True
    assert len(result['stdout']) == 100
    assert result['stdout_full_len'] == 5001


def test_run_python_namespace_persists_only_when_shared():
    shared = {}
    W.run_python(shared, 'marker = 7')
    assert W.run_python(shared, 'marker')['value'] == '7'
    fresh = {}
    assert W.run_python(fresh, "print('marker' in dir())")['stdout'].strip() == 'False'


def test_run_python_sets_underscore_for_followup_calls():
    ns = {}
    W.run_python(ns, '5 + 5')
    assert W.run_python(ns, '_ * 2')['value'] == '20'


# ------------------------------------------------------------- liveness probe

def test_pid_alive_is_read_only():
    """The probe must never signal the process it inspects.

    ``os.kill(pid, 0)`` looks like the obvious liveness check and on Windows
    it terminates the target instead.  This test would fail catastrophically
    (or hang) if the Windows branch regressed to that idiom, so it also
    documents why the branch exists.
    """
    assert W._pid_alive(os.getpid()) is True
    assert W._pid_alive(0) is False
    assert W._pid_alive(-1) is False


# ---------------------------------------------------------------- transports

def test_transport_key_is_stable_and_path_normalized():
    a = W.transport_key(ROOT, 'limbus')
    b = W.transport_key(ROOT + os.sep, 'limbus')
    c = W.transport_key(ROOT, 'other')
    assert a == b
    assert a != c


def test_default_transport_includes_pid(monkeypatch):
    """Endpoints are per-process, so an orphan cannot steal a connection."""
    monkeypatch.setattr(W.os, 'name', 'nt')
    kind, one = W.default_transport(ROOT, 'limbus', 111)
    _, two = W.default_transport(ROOT, 'limbus', 222)
    assert kind == 'pipe'
    assert one != two
    assert one.endswith('-111')
    assert two.endswith('-222')


def test_default_transport_falls_back_to_tcp_for_long_paths(monkeypatch):
    monkeypatch.setattr(W.os, 'name', 'posix')
    kind, name = W.default_transport('x' * 200, 'limbus', 7)
    assert kind == 'tcp'
    assert name.startswith('127.0.0.1:')


# ------------------------------------------------------------- state layout

def test_state_paths_are_under_the_state_dir():
    paths = W.state_paths(ROOT, 'limbus')
    base = os.path.join(ROOT, W.STATE_DIRNAME, 'limbus')
    assert paths['base'] == base
    for key in ('daemon', 'eh', 'logs', 'lock'):
        assert paths[key].startswith(base)


def test_write_json_atomic_leaves_no_temp_file(tmp_path):
    target = tmp_path / 'record.json'
    W._write_json_atomic(target, {'a': 1})
    assert json.loads(target.read_text(encoding='utf-8')) == {'a': 1}
    assert list(tmp_path.iterdir()) == [target]


# ------------------------------------------------------- EH proof cache shape

def _fake_fixture(tmp_path):
    metadata = tmp_path / 'global-metadata.dat'
    binary = tmp_path / 'GameAssembly.dll'
    metadata.write_bytes(b'meta')
    binary.write_bytes(b'bin')
    return types.SimpleNamespace(
        id='fake', metadata=metadata, binary=binary, game_dir=tmp_path)


def test_eh_cache_round_trips(tmp_path):
    fixture = _fake_fixture(tmp_path)
    log = W._Log(str(tmp_path / 'logs' / 'daemon.log'))
    session = W.WarmSession(str(tmp_path), fixture, log)
    session.source_digest = 'digest'

    # a cache for the same identity is accepted
    payload = session._eh_identity()
    payload['helpers'] = {'0x180435740': 'rethrow_va'}
    W._write_json_atomic(session.paths['eh'], payload)
    assert session._eh_cache_get() == {0x180435740: 'rethrow_va'}


def test_eh_cache_is_rejected_when_any_identity_field_moves(tmp_path):
    fixture = _fake_fixture(tmp_path)
    log = W._Log(str(tmp_path / 'logs' / 'daemon.log'))
    session = W.WarmSession(str(tmp_path), fixture, log)
    session.source_digest = 'digest'
    payload = session._eh_identity()
    payload['helpers'] = {'1': 'rethrow_va'}
    W._write_json_atomic(session.paths['eh'], payload)

    # a source edit must invalidate the proof: the scan's result is a
    # statement about this exact code, not about the fixture alone
    session.source_digest = 'different'
    assert session._eh_cache_get() is None

    # so must a different binary
    session.source_digest = 'digest'
    (tmp_path / 'GameAssembly.dll').write_bytes(b'changed')
    assert session._eh_cache_get() is None


def test_eh_cache_tolerates_missing_or_corrupt_files(tmp_path):
    fixture = _fake_fixture(tmp_path)
    log = W._Log(str(tmp_path / 'logs' / 'daemon.log'))
    session = W.WarmSession(str(tmp_path), fixture, log)
    session.source_digest = 'digest'
    assert session._eh_cache_get() is None
    os.makedirs(os.path.dirname(session.paths['eh']), exist_ok=True)
    with open(session.paths['eh'], 'w', encoding='utf-8') as fh:
        fh.write('{not json')
    assert session._eh_cache_get() is None
    W._write_json_atomic(session.paths['eh'], {'helpers': 'nonsense'})
    assert session._eh_cache_get() is None


# ----------------------------------------------- private-attribute contracts

def test_lifter_exposes_the_eh_helper_set_attribute():
    """The daemon injects a cached proof into ``Lifter.eh_helper_set``.

    ``_ensure_eh_helper_set`` returns immediately when that attribute is not
    None, which is what turns a 35-48s scan into a cache hit.  If a future
    refactor renames it, this test fails loudly instead of the daemon
    silently re-scanning on every session.
    """
    import inspect

    from il2cpp import Lifter
    from il2cpp.dec import structure

    source = inspect.getsource(structure)
    assert 'eh_helper_set' in source
    # the lifter's own reads of the proof
    from il2cpp.lifter import calls
    assert 'eh_helper_set' in inspect.getsource(calls)
    assert hasattr(Lifter, '__init__')


def test_il2cpp_accepts_a_per_session_synthetic_allocator():
    """Sessions must not share the module-level ``_SYNTH_NEXT_VA`` list."""
    import inspect

    from il2cpp.runtime import types as runtime_types

    source = inspect.getsource(runtime_types)
    assert '_synthetic_allocator' in source
    assert "_SYNTH_NEXT_VA" in source
    # the fallback is a module-level mutable list: sharing it between
    # sessions would interleave their synthetic type rows
    assert isinstance(runtime_types._SYNTH_NEXT_VA, list)


def test_synth_base_is_not_the_module_default():
    """A session's arena must not alias the process-wide fallback.

    ``il2cpp/runtime/types.py`` keeps ``_SYNTH_NEXT_VA = [0x70000000]`` as a
    module-level mutable list and uses it as the allocator when the instance
    has no ``_synthetic_allocator``.  Two sessions sharing that list would
    interleave synthetic type rows, so the daemon installs a private one.
    """
    from il2cpp.runtime import types as runtime_types

    assert isinstance(runtime_types._SYNTH_NEXT_VA, list)
    assert W.SYNTH_BASE == runtime_types._SYNTH_NEXT_VA[0]


def test_new_decompiler_installs_a_private_arena(tmp_path, monkeypatch):
    """Each session gets its own allocator list, never the shared one."""
    import il2cpp as il2cpp_pkg
    from il2cpp.runtime import types as runtime_types

    created = []

    class _FakeLifter:
        def __init__(self, il):
            self.il = il
            self.eh_helper_set = None

    class _FakeDecompiler:
        def __init__(self, lifter):
            self.lifter = lifter

    monkeypatch.setattr(il2cpp_pkg, 'Lifter', _FakeLifter)
    monkeypatch.setattr(il2cpp_pkg, 'Decompiler', _FakeDecompiler)

    fixture = _fake_fixture(tmp_path)
    log = W._Log(str(tmp_path / 'logs' / 'daemon.log'))
    session = W.WarmSession(str(tmp_path), fixture, log)
    session.il = types.SimpleNamespace()
    session.source_digest = 'digest'

    session.new_decompiler()
    first = session.il._synthetic_allocator
    session.new_decompiler()
    second = session.il._synthetic_allocator

    assert first is not runtime_types._SYNTH_NEXT_VA
    assert first is not second          # a reset must not inherit the arena
    assert first == [W.SYNTH_BASE]
    created.append(first)


# --------------------------------------------------------------- job objects

def test_job_is_ready_before_it_is_queued():
    """The worker may finish a job before the submitter starts waiting."""
    job = W.Job(1, 'py', 'code', None, 10.0)
    assert job.done.is_set() is False
    job.done.set()
    assert job.done.wait(0.1) is True
    assert job.describe()['id'] == 1


# ------------------------------------------------------------------ CLI shape

def test_parser_accepts_common_options_on_either_side():
    parser = W.build_parser()
    before = parser.parse_args(['--root', '/tmp', '--fixture', 'x', 'status'])
    after = parser.parse_args(['status', '--root', '/tmp', '--fixture', 'x'])
    assert before.root == after.root == '/tmp'
    assert before.fixture == after.fixture == 'x'


def test_parser_keeps_top_level_defaults_when_subcommand_omits_them():
    parser = W.build_parser()
    args = parser.parse_args(['--root', '/tmp', 'status'])
    assert args.root == '/tmp'
    assert args.quiet is False


def test_lift_requires_exactly_one_identity():
    parser = W.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(['lift'])
    with pytest.raises(SystemExit):
        parser.parse_args(['lift', '--mi', '1', '--va', '0x10'])
    assert parser.parse_args(['lift', '--mi', '1']).mi == 1


def test_help_text_names_the_core_bindings():
    for name in ('il', 'meta', 'dec', 'lift(', 'mi_of(', 'find_method('):
        assert name in W.HELP_TEXT
