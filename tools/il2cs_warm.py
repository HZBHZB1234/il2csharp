#!/usr/bin/env python3
"""il2cs_warm - one warm process that answers analysis questions fast.

The decompiler is expensive to *start* and cheap to *use*: on the archived
limbus fixture a cold load costs ~95s (58s of it inside
``find_registrations``) plus a one-time 35-48s ``eh_helper_set`` proof on the
first lift, while a warm lift costs 3-300ms.  Any workflow that starts a
fresh process per question pays the cold cost every time.  This script keeps
one process warm and talks to it over a local socket, so the expensive part
happens once per daemon rather than once per question.

It is deliberately **not** a plugin, not a library change, and not a build
path: ``il2cpp/`` is untouched, and a full rebuild still goes through
``python il2csharp.py --workers N``.

Quick start
-----------
    python tools/il2cs_warm.py status
    python tools/il2cs_warm.py py --code "print(len(meta.methods))"
    python tools/il2cs_warm.py lift --mi 25293
    python tools/il2cs_warm.py py --file scratch.py
    python tools/il2cs_warm.py stop

The first command starts the daemon and blocks ~95s while it loads; every
command after that is milliseconds.  See ``docs/il2cs-warm.md`` for the full
guide and ``help()`` (available inside ``py``) for the namespace cheat sheet.

Contract
--------
* ``il2cpp/`` is never modified.  Two private attributes are used and both
  are pinned by tests so a future rename fails loudly instead of silently
  getting slower: ``Lifter.eh_helper_set`` (the program-wide throw-helper
  proof) and ``Il2Cpp._synthetic_allocator`` (per-session synthetic VAs).
* Bodies come from ``Decompiler.lift_method`` unchanged.  This tool adds no
  pass and changes no rendering.
* Reuse is deterministic: the same method lifts identically whether it is
  the 1st or the 400th lift on a long-lived decompiler, in either order, and
  whether or not the EH proof was injected from cache.  Tests pin all four.
* ``PYTHONHASHSEED=0`` is forced when the client spawns the daemon (repo
  contract: set iteration order otherwise leaks into generated temp names).
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import io
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import traceback

PROTOCOL = 1

DEFAULT_START_TIMEOUT = 300.0     # cold load is ~95s; leave room for a slow disk
DEFAULT_CALL_TIMEOUT = 60.0       # one `py` call; override with --timeout 0
DEFAULT_IDLE_TIMEOUT = 8 * 3600.0
DEFAULT_STDOUT_LIMIT = 200_000    # chars kept in the response; the rest spills

SYNTH_BASE = 0x70000000           # private synthetic-VA arena per session
STATE_DIRNAME = '.warm'
PROGRESS_EVERY = 5.0

# Windows pipe flags (documented constants; _winapi takes raw ints).
_PIPE_DUPLEX = 0x00000003
_PIPE_BYTE = 0x00000000
_PIPE_WAIT = 0x00000000
_PIPE_UNLIMITED = 255
_ERROR_PIPE_CONNECTED = 535
_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _write_json_atomic(path, payload):
    """Build the text in memory, then write once (repo file-safety rule)."""
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + '\n'
    parent = os.path.dirname(str(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = str(path) + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)
    os.replace(tmp, str(path))


def _read_json(path):
    try:
        with open(str(path), 'r', encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _pid_alive(pid):
    """Read-only liveness probe.

    Never use ``os.kill(pid, 0)`` on Windows: CPython maps any signal other
    than CTRL_C_EVENT/CTRL_BREAK_EVENT straight onto TerminateProcess, so the
    "is it alive" idiom kills the process it asks about.
    """
    if not pid or pid <= 0:
        return False
    if os.name != 'nt':
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
        return True
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == _STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return False


def _rss_mb():
    """Current working set, or None when the platform refuses to say."""
    if os.name != 'nt':
        try:
            import resource
            return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1)
        except Exception:
            return None
    try:
        import ctypes
        from ctypes import wintypes

        class _PMC(ctypes.Structure):
            _fields_ = [
                ('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD),
                ('PeakWorkingSetSize', ctypes.c_size_t),
                ('WorkingSetSize', ctypes.c_size_t),
                ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                ('QuotaPagedPoolUsage', ctypes.c_size_t),
                ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                ('PagefileUsage', ctypes.c_size_t),
                ('PeakPagefileUsage', ctypes.c_size_t),
            ]

        # Without explicit argtypes ctypes truncates the 64-bit handle to
        # 32 bits on some builds, GetProcessMemoryInfo then fails and the
        # whole probe silently reads as "unknown".
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        psapi = ctypes.WinDLL('psapi', use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

        pmc = _PMC()
        pmc.cb = ctypes.sizeof(_PMC)
        if not psapi.GetProcessMemoryInfo(
                k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return None
        return round(pmc.WorkingSetSize / (1024.0 * 1024.0), 1)
    except Exception:
        return None


def _truncate(text, limit):
    if limit and len(text) > limit:
        return text[:limit], True
    return text, False


def _safe_repr(value, limit=4000):
    try:
        text = repr(value)
    except Exception as ex:                      # a hostile __repr__
        return '<unrepresentable: %s>' % type(ex).__name__
    return text[:limit] + ('...' if len(text) > limit else '')


# --------------------------------------------------------------------------
# transports: one line of JSON per request, one line per response
# --------------------------------------------------------------------------

class _FileConn:
    """A connection backed by an already-open binary file object."""

    __slots__ = ('_f',)

    def __init__(self, f):
        self._f = f

    def readline(self):
        return self._f.readline()

    def write(self, data):
        self._f.write(data)

    def flush(self):
        self._f.flush()

    def close(self):
        try:
            self._f.close()
        except Exception:
            pass


class _SockConn:
    __slots__ = ('_f', '_s')

    def __init__(self, f, s):
        self._f, self._s = f, s

    def readline(self):
        return self._f.readline()

    def write(self, data):
        self._f.write(data)

    def flush(self):
        self._f.flush()

    def close(self):
        try:
            self._f.close()
        except Exception:
            pass
        try:
            self._s.close()
        except Exception:
            pass


class PipeListener:
    """Windows named-pipe listener that never leaves a connect gap.

    A single ``CreateNamedPipe`` instance accepts exactly one client and must
    be recreated afterwards; recreating it lazily leaves a window where a
    client gets ERROR_FILE_NOT_FOUND.  So a small pool of instances is kept
    ready and topped up the moment one is handed out.
    """

    kind = 'pipe'

    def __init__(self, name, backlog=4):
        import _winapi
        self._winapi = _winapi
        self.name = name
        self._free = queue.Queue()
        for _ in range(max(1, backlog)):
            self._free.put(self._create())

    def _create(self):
        return self._winapi.CreateNamedPipe(
            self.name, _PIPE_DUPLEX, _PIPE_BYTE | _PIPE_WAIT, _PIPE_UNLIMITED,
            65536, 65536, 0, 0)

    def _refill(self):
        try:
            self._free.put(self._create())
        except Exception:
            pass

    def accept(self):
        import msvcrt
        handle = self._free.get()
        try:
            self._winapi.ConnectNamedPipe(handle, 0)
        except OSError as ex:
            # A client that connected between Create and Connect lands here.
            if getattr(ex, 'winerror', None) != _ERROR_PIPE_CONNECTED:
                try:
                    self._winapi.CloseHandle(handle)
                except Exception:
                    pass
                return self.accept()
        threading.Thread(target=self._refill, daemon=True).start()
        fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
        return _FileConn(os.fdopen(fd, 'r+b', 0))

    def close(self):
        while True:
            try:
                handle = self._free.get_nowait()
            except queue.Empty:
                return
            try:
                self._winapi.CloseHandle(handle)
            except Exception:
                pass


class UnixListener:
    kind = 'unix'

    def __init__(self, path):
        self.name = path
        try:
            os.unlink(path)
        except OSError:
            pass
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(path)
        self._sock.listen(8)

    def accept(self):
        conn, _ = self._sock.accept()
        return _SockConn(conn.makefile('rwb'), conn)

    def close(self):
        try:
            self._sock.close()
        except Exception:
            pass


class TcpListener:
    kind = 'tcp'

    def __init__(self, host='127.0.0.1', port=0):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((host, port))
        self._sock.listen(8)
        self.host, self.port = self._sock.getsockname()[:2]
        self.name = '%s:%d' % (self.host, self.port)

    def accept(self):
        conn, _ = self._sock.accept()
        return _SockConn(conn.makefile('rwb'), conn)

    def close(self):
        try:
            self._sock.close()
        except Exception:
            pass


def transport_key(root, fixture_id):
    raw = ('%s|%s' % (os.path.normcase(os.path.abspath(root)), fixture_id)).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()[:16]


def default_transport(root, fixture_id, pid):
    """A per-process endpoint.

    The pid is part of the name on purpose.  A name derived only from
    (root, fixture) is shared by every daemon that ever ran there, so a
    forgotten orphan silently steals the next client's connection and answers
    it with the wrong token.  A pid-suffixed name makes a new daemon
    unreachable by accident, and ``stop`` still finds the current one through
    ``daemon.json``.
    """
    key = transport_key(root, fixture_id)
    if os.name == 'nt':
        return 'pipe', '\\\\.\\pipe\\il2cs-warm-%s-%d' % (key, pid)
    path = os.path.join(state_dir(root, fixture_id), 'daemon-%d.sock' % pid)
    if len(path) > 90:                      # AF_UNIX path limit is ~104 bytes
        return 'tcp', '127.0.0.1:0'
    return 'unix', path


def connect(name, kind, timeout=10.0):
    if kind == 'pipe':
        return _FileConn(open(name, 'r+b', buffering=0))
    if kind == 'unix':
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect(name)
        sock.settimeout(None)
        return _SockConn(sock.makefile('rwb'), sock)
    host, port = name.rsplit(':', 1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    sock.connect((host, int(port)))
    sock.settimeout(None)
    return _SockConn(sock.makefile('rwb'), sock)


# --------------------------------------------------------------------------
# state directory
# --------------------------------------------------------------------------

def state_dir(root, fixture_id):
    return os.path.join(os.path.abspath(root), STATE_DIRNAME, fixture_id)


def state_paths(root, fixture_id):
    base = state_dir(root, fixture_id)
    return {
        'base': base,
        'daemon': os.path.join(base, 'daemon.json'),
        'eh': os.path.join(base, 'eh-cache.json'),
        'logs': os.path.join(base, 'logs'),
        'lock': os.path.join(base, 'spawn.lock'),
    }


class _Log:
    """Append-only log file; never raises into the caller."""

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
        except Exception:
            pass

    def __call__(self, msg):
        line = '[%s] %s\n' % (time.strftime('%Y-%m-%dT%H:%M:%S'), msg)
        with self._lock:
            try:
                with open(self.path, 'a', encoding='utf-8', newline='\n') as fh:
                    fh.write(line)
            except Exception:
                pass

    def spill(self, name, text):
        path = os.path.join(os.path.dirname(self.path), name)
        try:
            with open(path, 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(text)
            return path
        except Exception:
            return None


# --------------------------------------------------------------------------
# the warm session
# --------------------------------------------------------------------------

HELP_TEXT = """\
il2cs_warm namespace
  il      Il2Cpp instance (shared, read-only across sessions)
  meta    il.meta
  dec     this session's Decompiler
  lift(mi)                -> list[str] body lines
  lift_va(va)             -> dict {mi, owners, owner, body} for an address
  td(i)                   -> TypeDef row
  mi_of(va)               -> [mi, ...] every metadata owner of an address
  find_method(pattern)    -> [(mi, 'Type.Name.Method')] substring match
  find_type(pattern)      -> [(ti, 'Namespace.Name')]
  mname(mi)               -> 'Namespace.Type.Method'
  help()                  -> this text
  SRC                     repo root as a path string
  warm                    the WarmSession object itself
The value of the last expression is returned in `value`; `print()` output
goes to `stdout`.  Use `--ns NAME` to keep globals between calls.
"""


class WarmSession:
    """One loaded fixture plus one live Lifter/Decompiler pair."""

    def __init__(self, root, fixture, log):
        self.root = os.path.abspath(root)
        self.fixture = fixture
        self.log = log
        self.il = None
        self.lifter = None
        self.dec = None
        self.boot_ms = 0.0
        self.eh_state = 'cold'          # cold | hit | computing | computed
        self.eh_helpers = 0
        self.source_digest = None
        self._namespaces = {}
        self._ns_lock = threading.Lock()
        self._method_index = None
        self._type_index = None
        self.paths = state_paths(self.root, fixture.id)

    # -- boot ------------------------------------------------------------

    def boot(self):
        t0 = time.monotonic()
        self.source_digest = _source_digest(self.root)
        self.log('loading %s (%s)' % (self.fixture.id, self.fixture.metadata))
        self.il = _load_fixture(self.fixture)
        self.log('loaded in %.1fs; building session' % (time.monotonic() - t0))
        self.new_decompiler()
        self.boot_ms = round((time.monotonic() - t0) * 1000.0, 1)
        self.log('boot complete in %.1fs' % (self.boot_ms / 1000.0))

    def new_decompiler(self):
        """A fresh Lifter/Decompiler over the already-loaded runtime.

        Cheap (~2.7s) once ``eh_helper_set`` is known, which is why the proof
        is cached on disk: the alternative is re-running a 35-48s scan of
        every pad-bearing method in the binary.
        """
        from il2cpp import Decompiler, Lifter
        il = self.il
        # Per-session synthetic VAs.  `_SYNTH_NEXT_VA` in il2cpp/runtime is a
        # module-level list used as a fallback allocator; sharing it between
        # sessions would interleave two sessions' synthetic type rows.
        il.__dict__['_synthetic_allocator'] = [SYNTH_BASE]
        lifter = Lifter(il)
        cached = self._eh_cache_get()
        if cached is not None:
            lifter.eh_helper_set = dict(cached)
            self.eh_state = 'hit'
            self.eh_helpers = len(cached)
        else:
            self.eh_state = 'cold'
            self.eh_helpers = 0
        self.lifter = lifter
        self.dec = Decompiler(lifter)
        with self._ns_lock:
            self._namespaces.clear()

    # -- EH helper proof cache -------------------------------------------

    def _eh_identity(self):
        return {
            'metadata_sha256': _sha256_file(str(self.fixture.metadata)),
            'binary_sha256': _sha256_file(str(self.fixture.binary)),
            'source_sha256': self.source_digest,
        }

    def _eh_cache_get(self):
        data = _read_json(self.paths['eh'])
        if not isinstance(data, dict):
            return None
        for key, value in self._eh_identity().items():
            if data.get(key) != value:
                return None
        helpers = data.get('helpers')
        if not isinstance(helpers, dict):
            return None
        out = {}
        for va, role in helpers.items():
            try:
                # decimal on write, hex tolerated on read
                out[int(va, 0) if isinstance(va, str) else int(va)] = role
            except (TypeError, ValueError):
                return None
        return out

    def ensure_eh(self):
        """Compute and cache the program-wide throw-helper proof once."""
        if getattr(self.lifter, 'eh_helper_set', None) is not None:
            self.eh_helpers = len(self.lifter.eh_helper_set)
            return
        self.eh_state = 'computing'
        t0 = time.monotonic()
        self.log('computing eh_helper_set (35-48s on limbus)')
        self.dec._ensure_eh_helper_set()
        proven = dict(getattr(self.lifter, 'eh_helper_set', None) or {})
        self.eh_helpers = len(proven)
        self.eh_state = 'computed'
        self.log('eh_helper_set proved %d helper(s) in %.1fs'
                 % (len(proven), time.monotonic() - t0))
        payload = self._eh_identity()
        payload['helpers'] = {str(va): role for va, role in proven.items()}
        try:
            os.makedirs(self.paths['base'], exist_ok=True)
            _write_json_atomic(self.paths['eh'], payload)
        except OSError as ex:
            self.log('could not write eh cache: %s' % ex)

    # -- namespaces ------------------------------------------------------

    def namespace(self, key):
        if key is None:
            return self._build_namespace()
        with self._ns_lock:
            ns = self._namespaces.get(key)
            if ns is None:
                ns = self._namespaces[key] = self._build_namespace()
            return ns

    def _build_namespace(self):
        il, dec = self.il, self.dec
        meta = il.meta

        def lift(mi):
            m = meta.methods[int(mi)]
            return dec.lift_method(m, meta.typedefs[m.declaring])

        def mi_of(va):
            addr = int(va, 0) if isinstance(va, str) else int(va)
            cands = getattr(il, 'addr_candidates', None) or {}
            return [payload for kind, payload in cands.get(addr, ())
                    if kind == 'method']

        def mname(mi):
            m = meta.methods[int(mi)]
            t = meta.typedefs[m.declaring]
            full = ((t.namespace + '.') if t.namespace else '') + t.name
            return '%s.%s' % (full, m.name)

        def lift_va(va):
            addr = int(va, 0) if isinstance(va, str) else int(va)
            owners = mi_of(addr)
            if not owners:
                raise KeyError('no metadata method at %#x' % addr)
            mi = owners[0]
            return {'mi': mi, 'owners': owners, 'owner': mname(mi),
                    'body': '\n'.join(lift(mi))}

        def td(i):
            return meta.typedefs[int(i)]

        def find_method(pattern):
            q = str(pattern).lower()
            return [(mi, name) for mi, name, low in _method_name_index(self)
                    if q in low]

        def find_type(pattern):
            q = str(pattern).lower()
            return [(ti, name) for ti, name, low in _type_name_index(self)
                    if q in low]

        return {
            '__name__': '__il2cs__',
            'il': il, 'meta': meta, 'dec': dec,
            'lift': lift, 'lift_va': lift_va, 'td': td, 'mi_of': mi_of,
            'find_method': find_method, 'find_type': find_type,
            'mname': mname, 'help': lambda: HELP_TEXT,
            'SRC': self.root, 'warm': self,
        }


def _source_digest(root):
    try:
        sys.path.insert(0, os.path.join(root, 'tools'))
        from corpus_common import source_fingerprints
        fp = source_fingerprints(root)
    except Exception:
        return None
    return hashlib.sha256(
        json.dumps(fp, sort_keys=True).encode('utf-8')).hexdigest()


def _method_name_index(session):
    """[(mi, 'Type.Name.Method', 'type.name.method')] -- display and match.

    The lowercase form is kept beside the original so a search stays
    case-insensitive without printing a lowercased name back at the user.
    """
    if session._method_index is None:
        meta = session.il.meta
        rows = []
        for mi, m in enumerate(meta.methods):
            t = meta.typedefs[m.declaring]
            full = ((t.namespace + '.') if t.namespace else '') + t.name
            name = '%s.%s' % (full, m.name)
            rows.append((mi, name, name.lower()))
        session._method_index = rows
    return session._method_index


def _type_name_index(session):
    if session._type_index is None:
        rows = []
        for ti, t in enumerate(session.il.meta.typedefs):
            name = ((t.namespace + '.') if t.namespace else '') + t.name
            rows.append((ti, name, name.lower()))
        session._type_index = rows
    return session._type_index


def _load_fixture(fixture):
    """Metadata + binary + registrations; mirrors il2cpp/cli.py's load phase."""
    from il2cpp import Il2Cpp, Metadata, load_binary
    from il2cpp.binary import ELF

    meta = Metadata(str(fixture.metadata))
    bin_ = load_binary(str(fixture.binary))
    if bin_ is None:
        raise RuntimeError('unsupported binary format: %s' % fixture.binary)
    il = Il2Cpp(meta, bin_)
    il.assign_images()
    try:
        il.find_registrations()
    except RuntimeError:
        # The Android loader assumes a different registration struct shape
        # and lands on a silently wrong registration for a PE; same gate as
        # the CLI.
        if not isinstance(bin_, ELF):
            raise
        il.find_registrations_android()
    il.load_function_bounds()
    il.resolve_method_addrs()
    il.__dict__.setdefault('_mod_ptr_cache', {}).clear()
    return il


# --------------------------------------------------------------------------
# python execution
# --------------------------------------------------------------------------

def run_python(ns, code, stdout_limit=DEFAULT_STDOUT_LIMIT):
    """Execute `code` in `ns`; return a result envelope (never raises).

    The last top-level expression, if any, is evaluated separately so
    ``dec.lift_method(m, td)`` as a bare final line behaves like a REPL.
    """
    out = io.StringIO()
    started = time.monotonic()

    def envelope(**extra):
        text = out.getvalue()
        clipped, truncated = _truncate(text, stdout_limit)
        payload = {
            'ok': True, 'stdout': clipped, 'value': None,
            'elapsed_ms': round((time.monotonic() - started) * 1000.0, 1),
            'truncated': truncated, 'stdout_full_len': len(text),
        }
        payload.update(extra)
        return payload

    try:
        tree = ast.parse(code, '<il2cs>', 'exec')
    except SyntaxError as ex:
        return envelope(ok=False, error={
            'kind': 'syntax',
            'message': '%s (line %s)' % (ex.msg, ex.lineno),
            'hint': 'the snippet is compiled as a module body',
        })

    tail = None
    if tree.body and isinstance(tree.body[-1], ast.Expr):
        tail = ast.Expression(tree.body.pop().value)

    value_text = None
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            exec(compile(tree, '<il2cs>', 'exec'), ns)
            if tail is not None:
                value = eval(compile(tail, '<il2cs>', 'eval'), ns)
                ns['_'] = value
                # REPL convention: a None result is not printed.  Without this
                # `print(x)` as the last line echoes a spurious `None`.
                if value is not None:
                    value_text = _safe_repr(value)
        except SystemExit as ex:
            return envelope(ok=False, error={
                'kind': 'exit',
                'message': 'SystemExit(%r)' % (ex.code,),
                'hint': 'the daemon keeps running; only this call ended',
            })
        except BaseException as ex:              # report, never escape
            return envelope(ok=False, error={
                'kind': type(ex).__name__,
                'message': str(ex)[:2000],
                'hint': 'the traceback is in the daemon log',
            }, traceback=traceback.format_exc())
    return envelope(value=value_text)


# --------------------------------------------------------------------------
# daemon
# --------------------------------------------------------------------------

class Job:
    __slots__ = ('id', 'kind', 'code', 'ns', 'timeout', 'started', 'state',
                 'done', 'result')

    def __init__(self, jid, kind, code, ns, timeout):
        self.id = jid
        self.kind = kind
        self.code = code
        self.ns = ns
        self.timeout = timeout
        self.started = time.monotonic()
        self.state = 'queued'
        # Created before the job is queued: the worker may finish it before
        # the submitting thread reaches its own wait().
        self.done = threading.Event()
        self.result = None

    def describe(self):
        return {'id': self.id, 'kind': self.kind, 'state': self.state,
                'running_ms': round((time.monotonic() - self.started) * 1000.0, 1),
                'code_head': (self.code or '')[:120]}


class Daemon:
    """Serial job executor plus a socket front end.

    Lifting is not thread-safe (one shared Decompiler holds per-method
    state), so exactly one worker thread runs user code.  The listener thread
    and the job registry stay responsive, which is what makes a runaway
    snippet survivable: the client can still ask ``status`` while a job runs.
    """

    def __init__(self, root, fixture, listener, log, token,
                 idle_timeout=DEFAULT_IDLE_TIMEOUT,
                 stdout_limit=DEFAULT_STDOUT_LIMIT):
        self.root = root
        self.fixture = fixture
        self.listener = listener
        self.log = log
        self.token = token
        self.idle_timeout = idle_timeout
        self.stdout_limit = stdout_limit
        self.session = None
        self.started = time.monotonic()
        self.last_activity = time.monotonic()
        self.jobs = {}
        self._job_seq = 0
        self._jobs_lock = threading.Lock()
        self._queue = queue.Queue()
        self._stop = threading.Event()
        self.counters = {'calls': 0, 'lifts': 0, 'errors': 0}

    # -- lifecycle -------------------------------------------------------

    def start(self):
        self.session = WarmSession(self.root, self.fixture, self.log)
        self.session.boot()
        threading.Thread(target=self._worker, daemon=True,
                         name='il2cs-worker').start()
        threading.Thread(target=self._accept_loop, daemon=True,
                         name='il2cs-accept').start()
        threading.Thread(target=self._idle_watch, daemon=True,
                         name='il2cs-idle').start()

    def _idle_watch(self):
        while not self._stop.wait(30.0):
            if self._superseded():
                self.log('another daemon owns the record now; exiting')
                self._shutdown()
                return
            if self.idle_timeout <= 0:
                continue
            if time.monotonic() - self.last_activity > self.idle_timeout:
                self.log('idle for %.0fs; shutting down' % self.idle_timeout)
                self._stop.set()
                return

    def _superseded(self):
        """True when daemon.json no longer names this process.

        A healthy daemon always owns its record (``cmd_serve`` writes it
        before ``start()``), so a missing record means someone else took over
        or cleared it.  An orphan from an earlier run keeps ~1.3GB resident
        and cannot be asked to leave -- its token died with its record -- so
        it retires itself here.  This is the only cleanup path that needs
        neither a signal nor an authenticated request.
        """
        info = _read_json(self.session.paths['daemon'])
        if not isinstance(info, dict):
            return True
        pid = info.get('pid')
        return bool(pid) and int(pid) != os.getpid() and _pid_alive(int(pid))

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                conn = self.listener.accept()
            except Exception as ex:
                if self._stop.is_set():
                    return
                self.log('accept failed: %r' % (ex,))
                time.sleep(0.05)
                continue
            threading.Thread(target=self._serve_conn, args=(conn,),
                             daemon=True, name='il2cs-conn').start()

    # -- one client ------------------------------------------------------

    def _serve_conn(self, conn):
        try:
            hello = self._read(conn)
            if hello is None:
                return
            if hello.get('token') != self.token:
                self._write(conn, {'ok': False, 'error': {
                    'kind': 'auth', 'message': 'bad token',
                    'hint': 'stale daemon? run `stop` and retry'}})
                return
            if int(hello.get('protocol', 0)) != PROTOCOL:
                self._write(conn, {'ok': False, 'error': {
                    'kind': 'protocol',
                    'message': 'client protocol %r, daemon %d'
                               % (hello.get('protocol'), PROTOCOL),
                    'hint': 'run `restart` to reload the daemon'}})
                return
            self._write(conn, {'ok': True, 'protocol': PROTOCOL,
                               'pid': os.getpid(),
                               'fixture': self.fixture.id})
            while not self._stop.is_set():
                req = self._read(conn)
                if req is None:
                    return
                self.last_activity = time.monotonic()
                try:
                    resp = self.handle(req)
                except BaseException as ex:            # never kill the daemon
                    self.counters['errors'] += 1
                    self.log('handler crashed: %s' % traceback.format_exc())
                    resp = {'ok': False, 'error': {
                        'kind': type(ex).__name__, 'message': str(ex)[:2000],
                        'hint': 'daemon survived; see the log'}}
                self._write(conn, resp)
        except (BrokenPipeError, ConnectionError, OSError):
            pass
        except Exception:
            self.log('connection error: %s' % traceback.format_exc())
        finally:
            conn.close()

    @staticmethod
    def _read(conn):
        try:
            line = conn.readline()
        except (BrokenPipeError, ConnectionError, OSError):
            return None
        if not line:
            return None
        try:
            return json.loads(line.decode('utf-8'))
        except ValueError:
            return None

    @staticmethod
    def _write(conn, payload):
        try:
            conn.write(json.dumps(payload, ensure_ascii=False).encode('utf-8') + b'\n')
            conn.flush()
            return True
        except (BrokenPipeError, ConnectionError, OSError):
            return False

    # -- request handling ------------------------------------------------

    def handle(self, req):
        op = req.get('op')
        self.counters['calls'] += 1
        if op == 'ping':
            return {'ok': True, 'pid': os.getpid(), 'protocol': PROTOCOL}
        if op == 'status':
            return {'ok': True, 'status': self.status()}
        if op == 'stop':
            self.log('stop requested by client')
            threading.Thread(target=self._shutdown, daemon=True).start()
            return {'ok': True, 'stopping': True}
        if op == 'restart':
            t0 = time.monotonic()
            self.session.new_decompiler()
            return {'ok': True, 'reset_ms': round((time.monotonic() - t0) * 1000.0, 1),
                    'eh_state': self.session.eh_state,
                    'eh_helpers': self.session.eh_helpers}
        if op == 'eh':
            self.session.ensure_eh()
            return {'ok': True, 'eh_state': self.session.eh_state,
                    'eh_helpers': self.session.eh_helpers}
        if op == 'lift':
            return self._run_lift(req)
        if op == 'py':
            return self._run_py(req)
        if op == 'jobs':
            with self._jobs_lock:
                return {'ok': True, 'jobs': [j.describe() for j in self.jobs.values()]}
        return {'ok': False, 'error': {
            'kind': 'unknown-op', 'message': 'unknown op %r' % (op,),
            'hint': 'see `python tools/il2cs_warm.py --help`'}}

    def _shutdown(self):
        self._stop.set()
        try:
            self.listener.close()
        except Exception:
            pass
        paths = self.session.paths
        try:
            if os.path.exists(paths['daemon']):
                os.unlink(paths['daemon'])
        except OSError:
            pass
        # Hard exit: the worker thread may sit inside a long lift, and a
        # graceful join would block shutdown on user code we do not own.
        os._exit(0)

    def _run_lift(self, req):
        # Pay (and cache) the program-wide throw-helper proof before the first
        # lift: lift_method calls the scan internally, so without this hook the
        # 35-48s result is computed and then thrown away with the process.
        self.session.ensure_eh()
        mi = req.get('mi')
        va = req.get('va')
        code = ('import json\n'
                '_r = lift_va(%r)\n'
                'print(json.dumps({k: _r[k] for k in ("mi", "owners", "owner")}))\n'
                'print(_r["body"])' % (va,)) if va is not None else (
            'import json\n'
            '_r = lift(%d)\n'
            'print(json.dumps({"mi": %d, "owner": mname(%d)}))\n'
            'print("\\n".join(_r))' % (int(mi), int(mi), int(mi)))
        resp = self._submit('lift', code, None, req.get('timeout'))
        if resp.get('ok'):
            self.counters['lifts'] += 1
        return resp

    def _run_py(self, req):
        return self._submit('py', req.get('code') or '',
                            req.get('ns'), req.get('timeout'))

    def _submit(self, kind, code, ns_key, timeout):
        with self._jobs_lock:
            self._job_seq += 1
            job = Job(self._job_seq, kind, code, ns_key, timeout)
            self.jobs[job.id] = job
        self._queue.put(job)
        wait = timeout if timeout and timeout > 0 else None
        finished = job.done.wait(wait)
        if not finished:
            # Keep the entry: the worker still owns it, and a client that
            # polls `status` must be able to see what is holding the queue.
            queued = self._queue.qsize()
            behind = sum(1 for j in self.jobs.values() if j.state != 'done') - 1
            return {'ok': False, 'job_id': job.id, 'error': {
                'kind': 'timeout',
                'message': 'no result within %ss; job %d is still running'
                           % (timeout, job.id),
                'hint': ('the worker is busy (%d job(s) ahead); this call will '
                         'finish eventually -- poll `status`, or rerun with '
                         '--timeout 0 to wait' % max(behind, 0))
                        if queued or behind > 0 else
                        'poll with `status`, or rerun with --timeout 0'}}
        with self._jobs_lock:
            self.jobs.pop(job.id, None)
        return job.result

    def _worker(self):
        while True:
            job = self._queue.get()
            if job is None:
                return
            job.state = 'running'
            job.started = time.monotonic()
            try:
                ns = self.session.namespace(job.ns)
                job.result = run_python(ns, job.code, self.stdout_limit)
            except BaseException as ex:                # never kill the worker
                self.counters['errors'] += 1
                self.log('job %d crashed: %s' % (job.id, traceback.format_exc()))
                job.result = {'ok': False, 'error': {
                    'kind': type(ex).__name__, 'message': str(ex)[:2000],
                    'hint': 'daemon survived; see the log'}}
            job.state = 'done'
            if not job.result.get('ok'):
                self.counters['errors'] += 1
            job.done.set()
            # The submitting thread normally removes the entry; a timed-out
            # submit leaves it behind so `status` can still show the work.
            with self._jobs_lock:
                finished = self.jobs.get(job.id)
                if finished is job and job.done.is_set():
                    threading.Timer(5.0, self._reap, args=(job.id,)).start()

    def _reap(self, jid):
        with self._jobs_lock:
            job = self.jobs.get(jid)
            if job is not None and job.state == 'done':
                self.jobs.pop(jid, None)

    def status(self):
        paths = self.session.paths
        return {
            'pid': os.getpid(),
            'fixture': self.fixture.id,
            'uptime_s': round(time.monotonic() - self.started, 1),
            'boot_s': round(self.session.boot_ms / 1000.0, 1),
            'rss_mb': _rss_mb(),
            'transport': self.listener.kind,
            'endpoint': self.listener.name,
            'source_digest': self.session.source_digest,
            'eh_state': self.session.eh_state,
            'eh_helpers': self.session.eh_helpers,
            'eh_cache': paths['eh'] if os.path.exists(paths['eh']) else None,
            'counters': dict(self.counters),
            'queued': self._queue.qsize(),
            'idle_timeout_s': self.idle_timeout,
        }



# --------------------------------------------------------------------------
# client
# --------------------------------------------------------------------------

class DaemonError(Exception):
    pass


class Client:
    def __init__(self, root, fixture, log=None, quiet=False):
        self.root = os.path.abspath(root)
        self.fixture = fixture
        self.paths = state_paths(self.root, self.fixture.id)
        self.log = log or _Log(os.path.join(self.paths['logs'], 'daemon.log'))
        self.quiet = quiet
        self._conn = None

    # -- discovery -------------------------------------------------------

    def _info(self):
        return _read_json(self.paths['daemon'])

    def is_up(self):
        info = self._info()
        if not info:
            return False
        return _pid_alive(info.get('pid'))

    def _handshake(self, conn):
        conn.write(json.dumps({'token': self._info().get('token'),
                               'protocol': PROTOCOL}).encode('utf-8') + b'\n')
        conn.flush()
        line = conn.readline()
        if not line:
            raise DaemonError('daemon closed the connection during handshake')
        resp = json.loads(line.decode('utf-8'))
        if not resp.get('ok'):
            raise DaemonError((resp.get('error') or {}).get('message', 'handshake failed'))
        return resp

    def connection(self):
        if self._conn is not None:
            return self._conn
        info = self._info()
        if not info:
            raise DaemonError('no daemon record at %s' % self.paths['daemon'])
        conn = connect(info['endpoint'], info['transport'])
        self._handshake(conn)
        self._conn = conn
        return conn

    def call(self, request, timeout=DEFAULT_CALL_TIMEOUT):
        conn = self.connection()
        conn.write(json.dumps(request, ensure_ascii=False).encode('utf-8') + b'\n')
        conn.flush()
        if timeout and timeout > 0:
            deadline = time.monotonic() + timeout + 5.0
        else:
            deadline = None
        line = self._readline(conn, deadline)
        if line is None:
            raise DaemonError('daemon closed the connection (crashed or stopped)')
        return json.loads(line.decode('utf-8'))

    @staticmethod
    def _readline(conn, deadline):
        """Read one line, honouring a deadline on socket transports.

        A named pipe has no selectable timeout in stdlib Python, so the
        deadline there is advisory: the daemon's own job timeout is what
        actually bounds a call.  The client-side deadline matters for TCP.
        """
        if deadline is not None and hasattr(conn, '_s'):
            conn._s.settimeout(max(0.1, deadline - time.monotonic()))
            try:
                return conn.readline()
            except socket.timeout:
                return None
            finally:
                conn._s.settimeout(None)
        return conn.readline()

    # -- daemon lifecycle ------------------------------------------------

    def ensure(self, start_timeout=DEFAULT_START_TIMEOUT, on_progress=None):
        if self.is_up():
            try:
                self.connection()
                return
            except Exception:
                self._conn = None
                # A live pid with a dead endpoint is an orphan we cannot
                # authenticate against.  Ask it to leave, then start fresh;
                # otherwise every later call fails with "bad token".
                self._retire_orphan()
        self.start(start_timeout, on_progress)

    def _retire_orphan(self):
        """Best-effort shutdown of a daemon whose endpoint no longer answers.

        Never a signal and never a kill: the daemon is asked to exit through
        its own record.  If it does not, the next start simply uses a new
        pid-suffixed endpoint and the orphan keeps its own.
        """
        info = self._info()
        if not info:
            return
        try:
            self._conn = connect(info['endpoint'], info['transport'])
            self._handshake(self._conn)
            self.call({'op': 'stop'}, timeout=10)
        except Exception:
            pass
        finally:
            self._conn = None
        try:
            os.unlink(self.paths['daemon'])
        except OSError:
            pass

    def start(self, timeout=DEFAULT_START_TIMEOUT, on_progress=None):
        os.makedirs(self.paths['logs'], exist_ok=True)
        if self.is_up():
            return
        # Single-flight: two clients racing here would otherwise spawn two
        # daemons and burn 95s of loading twice.
        with self._spawn_lock(timeout):
            if self.is_up():
                return
            self._start_locked(timeout, on_progress)

    @contextlib.contextmanager
    def _spawn_lock(self, timeout):
        path = self.paths['lock']
        os.makedirs(os.path.dirname(path), exist_ok=True)
        deadline = time.monotonic() + min(timeout, 120.0)
        handle = None
        while handle is None:
            try:
                handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                # A lock older than the start timeout belongs to a spawn that
                # is already dead; stealing it is safer than waiting forever.
                try:
                    if time.time() - os.path.getmtime(path) > max(timeout, 60.0):
                        os.unlink(path)
                        continue
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    raise DaemonError(
                        'another client is already starting the daemon (%s); '
                        'wait for it or remove the lock' % path)
                time.sleep(0.2)
        try:
            os.write(handle, str(os.getpid()).encode('ascii'))
            yield
        finally:
            try:
                os.close(handle)
            except OSError:
                pass
            try:
                os.unlink(path)
            except OSError:
                pass

    def _start_locked(self, timeout, on_progress):
        # Remove a stale record from a daemon that died without cleaning up.
        try:
            if os.path.exists(self.paths['daemon']):
                os.unlink(self.paths['daemon'])
        except OSError:
            pass
        kind, _ = default_transport(self.root, self.fixture.id, 0)
        env = dict(os.environ)
        env['PYTHONHASHSEED'] = '0'          # repo contract
        env['PYTHONPATH'] = os.pathsep.join(
            [self.root, os.path.join(self.root, 'tools')] +
            [p for p in [env.get('PYTHONPATH')] if p])
        # --root/--fixture are top-level options: they must precede the
        # subcommand, or argparse rejects them.  The endpoint is omitted on
        # purpose: the daemon derives a pid-suffixed one and publishes it, so
        # no stale name can collide with an orphan from an earlier run.
        cmd = [sys.executable, os.path.abspath(__file__),
               '--root', self.root, '--fixture', self.fixture.id,
               'serve', '--transport', kind]
        kwargs = {}
        if os.name == 'nt':
            kwargs['creationflags'] = _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP
        else:
            kwargs['start_new_session'] = True
        child = subprocess.Popen(cmd, cwd=self.root, env=env, close_fds=True,
                                 stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, **kwargs)
        started = time.monotonic()
        last_report = 0.0
        while time.monotonic() - started < timeout:
            time.sleep(0.25)
            if child.poll() is not None:
                raise DaemonError(
                    'daemon exited immediately (status %s); see %s'
                    % (child.returncode,
                       os.path.join(self.paths['logs'], 'daemon.log')))
            if not self.is_up():
                continue
            try:
                self._conn = None
                self.connection()
                return
            except Exception:
                elapsed = time.monotonic() - started
                if on_progress and elapsed - last_report >= PROGRESS_EVERY:
                    last_report = elapsed
                    on_progress(elapsed)
        raise DaemonError(
            'daemon did not become ready within %.0fs; see %s'
            % (timeout, os.path.join(self.paths['logs'], 'daemon.log')))

    def stop(self):
        if not self.is_up():
            return False
        try:
            self.call({'op': 'stop'}, timeout=10)
        except Exception:
            pass
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if not self.is_up():
                return True
            time.sleep(0.1)
        return not self.is_up()


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def _resolve(root, fixture_id):
    sys.path.insert(0, os.path.join(root, 'tools'))
    sys.path.insert(0, root)
    try:
        import fixtures as fixtures_mod
    except Exception as ex:
        raise DaemonError('cannot import tools/fixtures.py: %s' % ex)
    try:
        return fixtures_mod.resolve(fixture_id)
    except Exception as ex:
        raise DaemonError(str(ex))


def _progress_printer(label):
    def report(elapsed):
        sys.stderr.write('\r%s %.0fs (cold load is ~95s on limbus)…'
                         % (label, elapsed))
        sys.stderr.flush()
    return report


def _finish_progress():
    sys.stderr.write('\r' + ' ' * 60 + '\r')
    sys.stderr.flush()


def _print_json(payload):
    sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + '\n')


def cmd_serve(args):
    root = os.path.abspath(args.root or os.getcwd())
    sys.path.insert(0, root)
    sys.path.insert(0, os.path.join(root, 'tools'))
    fixture = _resolve(root, args.fixture)
    paths = state_paths(root, fixture.id)
    os.makedirs(paths['logs'], exist_ok=True)
    log = _Log(os.path.join(paths['logs'], 'daemon.log'))
    token = hashlib.sha256(os.urandom(32)).hexdigest()[:32]

    endpoint = args.endpoint
    if args.transport == 'pipe':
        # Bind the pipe FIRST so a name collision surfaces here, and include
        # the pid so an orphan from an earlier run can never shadow us.
        name = endpoint or default_transport(root, fixture.id, os.getpid())[1]
        listener = PipeListener(name)
    elif args.transport == 'unix':
        name = endpoint or default_transport(root, fixture.id, os.getpid())[1]
        listener = UnixListener(name)
    else:
        host, _, port = (endpoint or '127.0.0.1:0').partition(':')
        listener = TcpListener(host or '127.0.0.1', int(port or 0))

    _write_json_atomic(paths['daemon'], {
        'pid': os.getpid(), 'protocol': PROTOCOL, 'fixture': fixture.id,
        'transport': listener.kind, 'endpoint': listener.name,
        'token': token, 'root': root, 'started': time.time(),
    })
    log('daemon %d listening on %s %s' % (os.getpid(), listener.kind, listener.name))

    daemon = Daemon(root, fixture, listener, log, token,
                    idle_timeout=args.idle_timeout,
                    stdout_limit=args.stdout_limit)
    try:
        daemon.start()
    except BaseException:
        log('boot failed: %s' % traceback.format_exc())
        try:
            os.unlink(paths['daemon'])
        except OSError:
            pass
        raise
    log('ready')
    try:
        while not daemon._stop.is_set():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    return 0


def _client(args):
    root = os.path.abspath(args.root or os.getcwd())
    fixture = _resolve(root, args.fixture)
    return Client(root, fixture, quiet=args.quiet)


def cmd_status(args):
    root = os.path.abspath(args.root or os.getcwd())
    fixture = _resolve(root, args.fixture)
    client = Client(root, fixture)
    if not client.is_up():
        payload = {'ok': True, 'running': False,
                   'state_file': client.paths['daemon'],
                   'hint': 'start it with any command (e.g. `status --start`)'}
        if args.start:
            client.ensure(on_progress=_progress_printer('starting'))
            _finish_progress()
            payload = {'ok': True, 'running': True,
                       'status': client.call({'op': 'status'})['status']}
        _print_json(payload)
        return 0
    try:
        payload = {'ok': True, 'running': True,
                   'status': client.call({'op': 'status'})['status']}
    except Exception as ex:
        payload = {'ok': False, 'running': False,
                   'error': {'kind': 'stale', 'message': str(ex),
                             'hint': 'run `stop` then retry'}}
        _print_json(payload)
        return 1
    _print_json(payload)
    return 0


def cmd_lift(args):
    client = _client(args)
    client.ensure(on_progress=_progress_printer('starting'))
    _finish_progress()
    request = {'op': 'lift', 'timeout': args.timeout}
    if args.mi is not None:
        request['mi'] = int(args.mi)
    else:
        request['va'] = str(args.va)
    resp = client.call(request, timeout=args.timeout)
    if not resp.get('ok'):
        _print_json(resp)
        return 1
    sys.stdout.write(resp.get('stdout') or '')
    return 0


def _read_code(args):
    if args.code is not None:
        return args.code
    if args.file:
        with open(args.file, 'r', encoding='utf-8') as fh:
            return fh.read()
    if args.stdin or not sys.stdin.isatty():
        return sys.stdin.read()
    raise DaemonError('no code: pass --code, --file, or pipe via stdin')


def cmd_py(args):
    code = _read_code(args)
    client = _client(args)
    client.ensure(on_progress=_progress_printer('starting'))
    _finish_progress()
    request = {'op': 'py', 'code': code, 'ns': args.ns, 'timeout': args.timeout}
    resp = client.call(request, timeout=args.timeout)
    if args.json:
        _print_json(resp)
        return 0 if resp.get('ok') else 1
    if resp.get('stdout'):
        sys.stdout.write(resp['stdout'])
        if not resp['stdout'].endswith('\n'):
            sys.stdout.write('\n')
    if resp.get('truncated'):
        sys.stderr.write('[stdout truncated at %d chars of %d]\n'
                         % (len(resp['stdout']), resp.get('stdout_full_len', 0)))
    if resp.get('value') is not None:
        sys.stdout.write(resp['value'] + '\n')
    if not resp.get('ok'):
        err = resp.get('error') or {}
        sys.stderr.write('error: %s: %s\n' % (err.get('kind'), err.get('message')))
        if err.get('hint'):
            sys.stderr.write('hint : %s\n' % err['hint'])
        return 1
    return 0


def cmd_find(args):
    client = _client(args)
    client.ensure(on_progress=_progress_printer('starting'))
    _finish_progress()
    what = 'find_type' if args.types else 'find_method'
    code = ('import json\n'
            'hits = %s(%r)\n'
            'print(json.dumps(hits[:%d], ensure_ascii=False))\n'
            'print("total", len(hits))' % (what, args.pattern, args.limit))
    resp = client.call({'op': 'py', 'code': code, 'timeout': args.timeout},
                       timeout=args.timeout)
    if not resp.get('ok'):
        _print_json(resp)
        return 1
    sys.stdout.write(resp.get('stdout') or '')
    return 0


def cmd_restart(args):
    client = _client(args)
    client.ensure(on_progress=_progress_printer('starting'))
    _finish_progress()
    resp = client.call({'op': 'restart'}, timeout=120)
    if args.eh:
        resp = client.call({'op': 'eh'}, timeout=0)
    _print_json(resp)
    return 0 if resp.get('ok') else 1


def cmd_stop(args):
    client = _client(args)
    stopped = client.stop()
    _print_json({'ok': True, 'stopped': stopped})
    return 0


def cmd_eh(args):
    """Pre-compute (and cache) the throw-helper proof without lifting."""
    client = _client(args)
    client.ensure(on_progress=_progress_printer('starting'))
    _finish_progress()
    resp = client.call({'op': 'eh'}, timeout=0)
    _print_json(resp)
    return 0 if resp.get('ok') else 1


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _add_common(parser, suppress_defaults):
    """Options that make sense before OR after the subcommand.

    ``argparse`` only accepts a top-level option before the subcommand, which
    is the opposite of how anyone types ``status --root .``.  Each subparser
    therefore declares the same options too, with ``SUPPRESS`` defaults so an
    unset one cannot overwrite the value the top level already parsed.
    """
    kwargs = {'default': argparse.SUPPRESS} if suppress_defaults else {}
    parser.add_argument('--root', help='repo root (default: current directory)', **kwargs)
    parser.add_argument('--fixture',
                        help='fixture id from fixtures/registry.json '
                             '(default: registry default)', **kwargs)
    parser.add_argument('--quiet', action='store_true',
                        help='suppress progress output',
                        **({'default': argparse.SUPPRESS} if suppress_defaults else {}))


def build_parser():
    ap = argparse.ArgumentParser(
        prog='il2cs_warm',
        description='Keep one decompiler process warm and query it over a socket.',
        epilog='Docs: docs/il2cs-warm.md   Cheat sheet: py --code "print(help())"')
    _add_common(ap, suppress_defaults=False)
    sub = ap.add_subparsers(dest='command', required=True)

    def new(name, **kwargs):
        p = sub.add_parser(name, **kwargs)
        _add_common(p, suppress_defaults=True)
        return p

    s = new('serve', help='run the daemon in the foreground (internal)')
    s.add_argument('--transport', default='pipe', choices=['pipe', 'unix', 'tcp'])
    s.add_argument('--endpoint', default=None)
    s.add_argument('--idle-timeout', type=float, default=DEFAULT_IDLE_TIMEOUT)
    s.add_argument('--stdout-limit', type=int, default=DEFAULT_STDOUT_LIMIT)
    s.set_defaults(func=cmd_serve)

    s = new('status', help='is it running, and how big is it')
    s.add_argument('--start', action='store_true', help='start it if it is not running')
    s.set_defaults(func=cmd_status)

    s = new('lift', help='print one method body')
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument('--mi', type=int, help='MethodDef row (the stable identity)')
    g.add_argument('--va', help='native address; prints every metadata owner')
    s.add_argument('--timeout', type=float, default=DEFAULT_CALL_TIMEOUT)
    s.set_defaults(func=cmd_lift)

    s = new('py', help='run python against the warm namespace')
    g = s.add_mutually_exclusive_group()
    g.add_argument('--code', help='inline snippet')
    g.add_argument('--file', help='read the snippet from a file')
    g.add_argument('--stdin', action='store_true', help='read the snippet from stdin')
    s.add_argument('--ns', default=None,
                   help='reuse one persistent namespace across calls')
    s.add_argument('--timeout', type=float, default=DEFAULT_CALL_TIMEOUT,
                   help='0 waits forever')
    s.add_argument('--json', action='store_true', help='print the raw envelope')
    s.set_defaults(func=cmd_py)

    s = new('find', help='substring search over method or type names')
    s.add_argument('pattern')
    s.add_argument('--types', action='store_true', help='search types, not methods')
    s.add_argument('--limit', type=int, default=50)
    s.add_argument('--timeout', type=float, default=DEFAULT_CALL_TIMEOUT)
    s.set_defaults(func=cmd_find)

    s = new('eh', help='compute and cache the throw-helper proof')
    s.set_defaults(func=cmd_eh)

    s = new('restart', help='rebuild the session (picks up il2cpp/ edits)')
    s.add_argument('--eh', action='store_true', help='also recompute the EH proof')
    s.set_defaults(func=cmd_restart)

    s = new('stop', help='shut the daemon down')
    s.set_defaults(func=cmd_stop)
    return ap


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except DaemonError as ex:
        sys.stderr.write('error: %s\n' % ex)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    sys.exit(main())
