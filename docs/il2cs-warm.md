# il2cs_warm — one warm process for analysis work

`tools/il2cs_warm.py` keeps one decompiler process alive and answers questions
over a local socket. It exists because this codebase is **expensive to start
and cheap to use**, and every workflow that spawns a fresh process per question
pays the start cost every time.

It is a script, not a plugin and not a library change: `il2cpp/` is untouched,
and a full rebuild still goes through `python il2csharp.py --workers N`.

---

## 1. Why (measured, limbus v39)

Every number below was measured on the archived fixture
(`fixtures/limbus/builds/limbus-v39-20261022`) with `PYTHONHASHSEED=0`.

### Cold start

| phase | time |
|---|---|
| `import il2cpp` | 0.6 s |
| `Metadata()` | 10.4 s |
| `load_binary()` | 0.3 s |
| **`find_registrations()`** | **58.2 s** |
| `load_function_bounds()` + `resolve_method_addrs()` | 1.6 s |
| `Lifter(il)` (includes `_init_runtime_ids`) | 2.5 s |
| **first lift's `_ensure_eh_helper_set()`** | **35–48 s** |
| **cold start to first useful answer** | **~95 s**, ~1.25 GB RSS |

### Warm

| operation | time |
|---|---|
| `ping` / `status` | < 1 ms |
| `py` (a trivial snippet) | 0.2–0.8 ms server-side |
| `lift` (small method) | 3–10 ms |
| `lift` (40 largest methods) | 4.6–9.2 s total |
| `restart` (new session, EH cache hit) | 4.7 s |
| RSS after 400 lifts | 1.37 GB (flat growth) |

So a daemon turns a 95-second question into a 10-millisecond one, and the
expensive part happens once per daemon instead of once per question.

### The hidden second cost: `eh_helper_set`

`Decompiler._lift_method` calls `_ensure_eh_helper_set()` first. That pass
scans **every pad-bearing method in the binary** to prove which native
addresses are the program's throw helpers (35–48 s on limbus). It short-circuits
when `Lifter.eh_helper_set` is not `None`.

The daemon therefore computes it once, writes it to
`.warm/<fixture>/eh-cache.json`, and injects it into every new `Lifter`:

```
warm session (Lifter + EH scan)   55.8 s
second session, cold EH scan      35.0 s   <- what you pay without the cache
injected session: ctor 2.69 s, 40 lifts 4.6 s
inject-vs-warm body diffs: []              <- byte-identical
cold-vs-warm   body diffs: []              <- byte-identical
```

The cache is keyed on `metadata_sha256` + `binary_sha256` + `source_sha256`, so
a fixture update **or any edit to `il2cpp/`** invalidates it. That is
deliberate: the proof is a statement about *this code* looking at *this
binary*, and reusing it after a source change would be a stale claim.

---

## 2. Quick start

```bash
python tools/il2cs_warm.py status --start      # starts the daemon, blocks ~95s once
python tools/il2cs_warm.py py --code "print(len(meta.methods))"
python tools/il2cs_warm.py lift --mi 175155
python tools/il2cs_warm.py find DungeonProgress.IsEmpty
python tools/il2cs_warm.py stop
```

The first command is the slow one. Everything after it is milliseconds, and
the daemon survives your shell, your editor, and the agent session that
started it.

`--root` and `--fixture` work before **or** after the subcommand.

---

## 3. The `py` command — the main tool

`py` runs Python against a namespace that already holds the loaded fixture.
It is the general-purpose escape hatch: anything you would write in a scratch
script, without paying the load.

```bash
python tools/il2cs_warm.py py --file scratch.py
python tools/il2cs_warm.py py --code "print(mname(175155))"
cat scratch.py | python tools/il2cs_warm.py py
```

### Namespace

| name | meaning |
|---|---|
| `il` | the `Il2Cpp` instance (shared, read-only) |
| `meta` | `il.meta` |
| `dec` | this session's `Decompiler` |
| `lift(mi)` | `list[str]` body lines for a MethodDef row |
| `lift_va(va)` | `{mi, owners, owner, body}` for a native address |
| `td(i)` | `TypeDef` row |
| `mi_of(va)` | every metadata owner of an address (shared bodies!) |
| `find_method(pattern)` | `[(mi, 'Type.Name.Method')]`, case-insensitive substring |
| `find_type(pattern)` | `[(ti, 'Namespace.Name')]` |
| `mname(mi)` | `'Namespace.Type.Method'` |
| `help()` | the cheat sheet, from inside the daemon |
| `SRC` | repo root as a string |
| `warm` | the `WarmSession` object |

The value of the **last expression** comes back in `value` (REPL style; `None`
is not echoed). `print()` output comes back in `stdout`. Use `--ns NAME` to
keep globals between calls; without it every call gets a fresh namespace, so
one snippet cannot poison the next.

### Recipes

Lift a method and write it to a file:

```bash
python tools/il2cs_warm.py py --code "
open('body.cs','w',encoding='utf-8').write('\n'.join(lift(175155)))
print('wrote body.cs')
"
```

Find every method whose name mentions a type, then lift the first few:

```bash
python tools/il2cs_warm.py py --code "
hits = find_method('RpgInventoryManager.')
print(len(hits), 'methods')
for mi, name in hits[:3]:
    print('=' * 60); print(name); print('\n'.join(lift(mi)))
"
```

Inspect a native address (shared bodies print every owner):

```bash
python tools/il2cs_warm.py lift --va 0x18255aa10
```

Batch-lift with a stable order and hash the result:

```bash
python tools/il2cs_warm.py py --timeout 0 --code "
import hashlib
rows = [(m.index, hashlib.sha256('\n'.join(lift(m.index)).encode()).hexdigest())
        for m in meta.methods if m.addr][:500]
print(len(rows), 'bodies hashed')
"
```

---

## 4. Response shape

Every call returns one JSON envelope:

```json
{
  "ok": true,
  "stdout": "...",
  "value": "repr of the last expression",
  "elapsed_ms": 12.3,
  "truncated": false,
  "stdout_full_len": 42
}
```

On failure:

```json
{
  "ok": false,
  "error": {"kind": "ZeroDivisionError",
            "message": "division by zero",
            "hint": "the traceback is in the daemon log"}
}
```

`error.kind` is one of `syntax`, `exit`, a Python exception type name,
`timeout`, `auth`, `protocol`, or `unknown-op`. A raw traceback is never
returned: it goes to the log, and the envelope carries a `hint` instead.

`stdout` is capped at 200 000 characters (`--stdout-limit` on `serve`); the
envelope reports `truncated` and the real length.

---

## 5. Failure modes, and what actually happens

| situation | behaviour |
|---|---|
| a snippet raises | `ok:false`, daemon survives |
| `sys.exit()` in a snippet | `ok:false`, kind `exit`, daemon survives |
| a snippet loops forever | the call returns `kind: "timeout"` with a `job_id`; the job keeps running, `status` stays responsive, later calls queue behind it |
| a snippet calls `os._exit` | the daemon dies; the next call starts a new one and reports a cold start |
| two clients start at once | a spawn lock makes one daemon, not two |
| a daemon is orphaned | it retires itself when it notices `daemon.json` no longer names it |
| `il2cpp/` changed under a running daemon | `source_digest` changes; `restart` picks up the new code in seconds, and the EH cache correctly misses |

**Deliberate non-behaviour.** `py` is *not* sandboxed: it can import modules,
write files, and read anything your user can. That is the point of an escape
hatch, and it is why the daemon binds a per-process named pipe (or a unix
socket) reachable only by your own user, with a random token in
`.warm/<fixture>/daemon.json`. There is no network listener unless you pass
`--transport tcp` explicitly.

**No process is ever killed.** Liveness is probed with `OpenProcess` +
`GetExitCodeProcess`; shutdown is a `stop` request over the socket. Never use
`os.kill(pid, 0)` as a liveness check on Windows — CPython maps it onto
`TerminateProcess` and it kills the process it asks about.

---

## 6. Commands

| command | purpose |
|---|---|
| `status [--start]` | running? pid, uptime, RSS, boot time, EH state, counters |
| `py` | run Python (see §3) |
| `lift --mi N` / `lift --va 0x…` | one method body |
| `find PATTERN [--types]` | substring search over method or type names |
| `eh` | compute and cache the throw-helper proof without lifting |
| `restart [--eh]` | rebuild the session (picks up `il2cpp/` edits) |
| `stop` | shut the daemon down |
| `serve` | run the daemon in the foreground (internal; used by `start`) |

---

## 7. Files on disk

Everything lives under `.warm/<fixture>/` (git-ignored):

```
.warm/limbus/
  daemon.json       pid, endpoint, token, protocol, root
  eh-cache.json     the throw-helper proof, keyed on the three hashes
  logs/daemon.log   append-only; tracebacks land here
  spawn.lock        single-flight guard while a daemon starts
```

Delete `.warm/` at any time; the only cost is recomputing the EH proof.

---

## 8. What this is not

- **Not a build path.** A full rebuild still runs
  `python il2csharp.py --fixture <id> --label <name> --workers N`. The daemon
  never emits a tree and never touches the `--workers` byte-identity contract.
- **Not a change to the decompiler.** Bodies come from
  `Decompiler.lift_method` unchanged. No pass was added, reordered, or
  modified.
- **Not a multi-fixture service.** One daemon serves one fixture; a second
  fixture is a second process (each costs ~1.3 GB). That is a deliberate
  memory trade.

---

## 9. How this is verified

Portable (`python -m pytest -m "not game" tests/test_warm_daemon.py`):
the execution envelope, truncation, namespace isolation, `SystemExit`
containment, the read-only liveness probe, transport naming (per-process,
long-path fallback), the EH cache's identity rules, and the two private
`il2cpp` attributes this tool depends on.

Real fixture (`python -m pytest --game limbus tests/test_game_warm_daemon.py`):

1. **Order independence** — the same methods lifted forward and in reverse on
   one long-lived `Decompiler` produce identical bodies.
2. **Reuse equals fresh** — a reused `Decompiler` matches a brand-new one.
3. **Injected proof equals fresh scan** — bodies are byte-identical whether
   `eh_helper_set` was scanned or loaded from cache.
4. **Session reset preserves bodies** — `restart` does not move any output.
5. **Cache round-trips** — the reader accepts what the writer wrote.

And an end-to-end gate run by hand: 30 methods (10 smallest, 10 median, 10
largest by native extent) lifted through the daemon vs. a fresh CLI process —
**byte-identical**.

The private attributes (`Lifter.eh_helper_set`, `Il2Cpp._synthetic_allocator`)
are pinned by tests so a future rename fails loudly rather than silently
making the daemon re-scan or share synthetic type rows between sessions.

---

## 10. Troubleshooting

**"bad token"** — an old daemon owns `daemon.json`. `stop`, then retry. (Fixed
going forward: endpoints are pid-suffixed, so a new daemon cannot collide with
an orphan.)

**It feels stuck for a minute and a half** — that is the cold load, and it
prints progress to stderr. `status` from another shell will show the pid as
soon as the record exists.

**`py` returns nothing** — the snippet had no final expression and printed
nothing. `print(...)` or end with an expression.

**A `timeout` error** — the worker is still on an earlier job. `status` shows
the queue; either wait, or use `--timeout 0` to block until it finishes.

**The EH cache keeps missing** — `source_digest` covers every file under
`il2cpp/` plus the launcher, so any edit invalidates it. That is intended;
`restart` after the edit and it will re-cache.
