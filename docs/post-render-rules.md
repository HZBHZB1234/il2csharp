# Post-render repair rules (shim ledger)

Generated from `il2cpp/dec/literal_rules.py` and checked by
`tests/test_post_render_chain.py::test_rule_ledger_in_sync`.  This is the
**sunset list** for the 17 text-level repairs that sit after `_render`.

Each row is a shim: it rewrites rendered text because the Lifter did not yet
carry the needed type/value through to render.  A row is removed when its
sunset condition holds — never by widening the rule to new shapes.

| order | rule | proof module | what it repairs | sunset condition |
|---:|---|---|---|---|
| 1 | r30 | `il2cpp/dec/refzero.py` | zero-RAX reference return | Lifter emits the declared return home for zero returns |
| 2 | r40 | `il2cpp/dec/charnarrow.py` | char integer literal narrowing | char homes are typed during render |
| 3 | r41 | `il2cpp/dec/intsigned.py` | signed int literal in uint range | signedness is carried on the typed value, not re-spelled at text |
| 4 | r42-A | `il2cpp/dec/intunsigned.py` | negative literal in unsigned home | unsigned homes are typed during render |
| 5 | r42-E | `il2cpp/dec/enumcast.py` | explicit enum cast from unique metadata enum | Lifter emits the enum cast from the typed home |
| 6 | r42-B | `il2cpp/dec/boolasint.py` | proved bool home retyped to int | bool/int home resolved before render |
| 7 | r43-A | `il2cpp/dec/refzeroassign.py` | zero literal into reference home becomes null | null literal is emitted at render |
| 8 | r43-B | `il2cpp/dec/boolzeroone.py` | 0/1 into bool home becomes false/true | bool literal is emitted at render |
| 9 | r45-A | `il2cpp/dec/objbool.py` | object byte-bool ternary home becomes bool | byte-boolean receivers are typed by the Lifter |
| 10 | r45-B | `il2cpp/dec/objboolcall.py` | object bool-return call home becomes bool | bool-returning calls carry their return type into the home |
| 11 | r46-A | `il2cpp/dec/floatbits.py` | binary32 bit pattern to shortest float literal | float literals are typed at render |
| 12 | r46-B | `il2cpp/dec/boolint.py` | bool home with out-of-domain integer retyped to int | bool/int home resolved before render |
| 13 | r48-U | `il2cpp/dec/narrowuint.py` | uint-range literal into byte/ushort home | narrow unsigned homes are typed during render |
| 14 | r49-D1 | `il2cpp/dec/zerofloat.py` | zero float literal into integral home | zero literal is typed by the home at render |
| 15 | r49-A1 | `il2cpp/dec/intwide.py` | above-UInt32 literal into int home (compile repair, NOT value-faithful) | Lifter recovers the real 64-bit home (no low32 substitution) |
| 16 | r50-B2 | `il2cpp/dec/wideshift.py` | operand-local ulong cast for immediate wide left shift | shift operand width is typed at render |
| 17 | r51-C5 | `il2cpp/dec/varshift.py` | operand-local ulong cast for variable-count wide left shift | shift operand width is typed at render |

## Rules for changing this layer

- **Adding** a rule is one `Rule(...)` row plus a proof module.  There is no
  chain to edit and no wrapper to hand-write.  The row's `name` is stable and
  is what pins and reports refer to.
- **Ordering** is output-contract: every rule promises a byte-for-byte decline
  and disjointness from the rules before it.  Reordering needs a full
  output-equivalence gate, not a local test.
- **Removing** a rule means deleting its row and its module once the sunset
  condition is proved.  Do not "simplify" a rule by widening its admitted
  shapes; that is how the r41/r49-A1/B2 family reached 17 mutually disjoint
  special cases.
- **Pins** for these rules are witness lines (`tests/_pin_support.py`), not
  whole-body SHAs, so a later rule rewriting another line of the same method
  does not force a refresh of this rule's pins.

## Honesty notes

- r49-A1 is a line-local compile repair of an already-rendered `int` home.
  Native `bt rdx,rax` uses the full 64-bit mask; the low32 spelling is **not**
  value-faithful.  It exists to make the tree compile, not to recover the
  source type.
- r50-B2 / r51-C3 / r51-C5 splice operand-local `(ulong)` casts.  An `int`
  sink after that splice is CS0034; the full-expression cast is CS0020 and
  wrong-valued.  Do not widen them to whole-expression casts.
