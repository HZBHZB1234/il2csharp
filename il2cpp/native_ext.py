"""Optional native kernels, loaded without a build step in the package.

`native/<name>/` holds small PyO3 crates (cargo, see each crate's README).
They are **optional**: every call site keeps its Python implementation and is
byte-identical when the kernel is absent, so `il2cpp` still runs from a fresh
clone with no toolchain. A kernel is an optimisation with a parity gate, never
a new requirement.

Search order for `load('maskkernel')`:
  1. an installed `il2cpp.maskkernel` extension module;
  2. `$IL2CSHARP_NATIVE/<name>.(pyd|so|dylib|dll)`;
  3. the in-repo dev build: `native/<name>/target/release/<name>.(dll|so|dylib)`.

`IL2CSHARP_NO_NATIVE=1` disables every kernel, which is how the parity check
compares a kernel against the Python it is supposed to replace.
"""
import importlib
import importlib.util
import os
from importlib.machinery import ExtensionFileLoader

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LOADED = {}


def disabled():
    return bool(os.environ.get('IL2CSHARP_NO_NATIVE'))


def load(name):
    """The extension module `name`, or None (see the module docstring)."""
    if name in _LOADED:
        return _LOADED[name]
    module = None
    if disabled():
        _LOADED[name] = None
        return None
    try:
        module = importlib.import_module('il2cpp.' + name)
    except ImportError:
        module = None
    candidates = []
    env = os.environ.get('IL2CSHARP_NATIVE')
    if env:
        candidates.append(os.path.join(env, name))
    candidates.append(os.path.join(ROOT, 'native', name, 'target', 'release', name))
    for base in candidates if module is None else ():
        for suffix in ('.pyd', '.so', '.dylib', '.dll'):
            path = base + suffix
            if not os.path.isfile(path):
                continue
            try:
                # ExtensionFileLoader is explicit about the suffix: Windows'
                # EXTENSION_SUFFIXES is just .pyd, while cargo emits .dll.
                # The module name must be the crate's own name -- the export is
                # `PyInit_<crate>`, so a prefixed name raises
                # "dynamic module does not define module export function".
                loader = ExtensionFileLoader(name, path)
                spec = importlib.util.spec_from_loader(name, loader)
                module = importlib.util.module_from_spec(spec)
                loader.exec_module(module)
                break
            except (ImportError, OSError):
                module = None
    _LOADED[name] = module
    return module
