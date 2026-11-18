from il2cpp.prelude import *  # noqa: F401,F403

# Inline `re.<fn>("literal", ...)` calls hoisted to compiled patterns:
# `re` caches 512 patterns, and a lift feeds it 300+ distinct literals,
# so the cache thrashed (re._compile: 17.2 s / 433 k calls / 21 k real
# compilations over 250 lifted methods). `re.sub(p, r, s, c, f)` IS
# `_compile(p, f).sub(r, s, c)`, so these are the same calls.
_RX_1 = re.compile(r'[\x00-\x1f\x7f]')

@dataclass
class CodeGenModule:
    name: str
    method_pointer_count: int
    method_pointers: int
    adjustor_thunk_count: int
    adjustor_thunks: int
    invoker_indices: int
    rgctx_ranges: int
    rgctxs: int



def meta_lit_repr(s: str) -> str:
    r = s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
    r = _RX_1.sub(lambda m: '\\u%04x' % ord(m.group(0)), r)
    if len(r) > 96:
        cut = 93
        while cut > 0 and r[cut - 1] == '\\':
            cut -= 1
        r = r[:cut] + '...'
    return '"%s"' % r
    return '"%s"' % r


# ----------------------------------------------------------------------------
# native -> pseudo-C# lifter
# ----------------------------------------------------------------------------



if HAVE_ICED:
    IMM_OPS = {OpKind.IMMEDIATE8, OpKind.IMMEDIATE16, OpKind.IMMEDIATE32, OpKind.IMMEDIATE64,
               OpKind.IMMEDIATE8TO16, OpKind.IMMEDIATE8TO32, OpKind.IMMEDIATE8TO64,
               OpKind.IMMEDIATE32TO64, OpKind.IMMEDIATE8_2ND}
else:
    IMM_OPS = set()
