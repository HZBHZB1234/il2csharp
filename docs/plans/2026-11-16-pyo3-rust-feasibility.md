# 计划：引入 PyO3/Rust 的可行性分析与落地方案（2026-11-16）

> **执行状态（2026-11-18 更新）**：P0 / P1 / P2a（T1a、T1b、T2、T2b）/
> P3-a / P3-b 已落地并逐阶段 commit；P2a-T3 未启动（T2 后不再需要）；
> P4 未启动（进入条件未满足）。实测汇总见 §9，全部数字都是本机
> limbus v39 的 `tools/perf/` 输出，不是估算。
>
> **一句话结论**：PyO3 可行、且本仓库已有先例（`iced-x86` 的 Python 绑定就是
> PyO3 扩展，Rust 1.93.1 已在本机）。但**先别用 Rust 重写 decompiler**：
> 实测 78% 的 lift CPU 在 `dec/` 的语句后处理 pass（正则/文本）上，而
> **启动与内存**这两个用户痛点，不需要 Rust——`mmap` + 结果缓存 + 列存 +
> 按需行对象（纯 Python，可选 numpy）就能拿到绝大部分收益。
> Rust 的唯一不可替代位置是**按 pass 迁移的文本内核**（P3），不是数据面。
> 执行后这一点被证实：数据面（T1a/T1b/T2/T2b）四个 commit 全部是 Python/numpy，
> 拿到 2.9× 加载与 −36% 私有内存；Rust 只在 P3-b 的 mask 内核上出场（−19% lift）。

---

## 0. 实测基线（本机，limbus v39，metadata 49.4 MB / 二进制 164 MB）

`PYTHONHASHSEED=0`，脚本见 `out/_perf/measure_load.py`、`lift_prof.py`、
`phase_split.py`（均为只读测量，不产出树）。

### 0.1 每个进程的加载成本

| 阶段 | 耗时 | 累计 RSS |
|---|---|---|
| `Metadata()` | 18.2 s | 537 MB |
| `load_binary()` | 0.44 s | 693 MB |
| `find_registrations()` | **63.3 s** | 979 MB |
| `load_function_bounds()` + `resolve_method_addrs()` | 3.6 s | 1070 MB |
| 首次 lift 触发 `_ensure_eh_helper_set()` | **35–48 s**（可缓存） | — |
| **单进程冷启动合计** | **≈ 130–140 s** | **≈ 1.07 GB / 1.4 M 存活对象** |

`find_registrations` 内部（cProfile）：`_scan_pinvoke_fill_cells` 86 s、
`scan_icall_cache` 45 s、`_find_metadata_registration` 42 s、9.5 M 次
`struct.unpack_from` —— 全是**对 164 MB 二进制逐 qword 的纯 Python 扫描**。

### 0.2 内存构成（tracemalloc，Python 堆 983 MB）

| 来源 | 量 |
|---|---|
| 二进制原始 bytes（含 BSS 视图） | 156 MB |
| `struct.unpack_from` 造出的 int 对象 | 139 + 43 MB |
| `.pdata` 函数范围表（2.8 M 条目） | 67 MB |
| metadata 行对象（MethodDef 58.5 + ParamDef 34.2 + vtable 26.2） | 119 MB |
| 注册扫描结果 dict（bss/icall/pinvoke/addr map） | ~136 MB |
| metadata 原始 blob | 47 MB |

**"Python 类头部"实测量化**：

| 行类型 | 行数 | 实例 | `__dict__` | 合计/行 |
|---|---|---|---|---|
| `MethodDef` | 319,100 | 56 B | 176 B | **232 B** |
| `TypeDef` | 51,032 | 56 B | 288 B | 344 B |
| `ParamDef` | 373,745 | 56 B | 64 B | 120 B |
| `FieldDef` | 204,205 | 56 B | 64 B | 120 B |
| `vtable_methods` | 3,261,284 | — | — | **≈ 117 MB（list + 非缓存 int）** |

即：**950 k 个 dataclass 行 + 3.26 M 个 int ≈ 420 MB**，这就是
「类头部 + `__dict__`」的全部代价；紧凑表示（`__slots__`/SoA/`array('I')`）
理论下界约 **45–60 MB**。

### 0.3 lift 成本（299,371 个有 native code 的方法）

| 指标 | 数值 |
|---|---|
| 均匀抽样 400 个：wall | 93.6 s（234 ms/方法，9,606 行输出） |
| —— `_decode`（iced-x86 解码） | **0.3 %** |
| —— `_analyze`（符号执行） | **14.7 %** |
| —— `_structure`（~25 个语句 pass） | **78.1 %** |
| —— `_final_text` | 0.8 % |
| 按 native extent 分层抽样 602 个 | mean 257 ms / median 40 ms；外推全语料 ≈ 21 CPU·h |
| 真实构建 `out/limbus/main_head_quality` | **151.6 min / 175,099 bodies / 24,791 files（workers=0→4）** |
| 小 fixture（293 文件，1,936 bodies）| 140 s，其中 **130 s 是 6 个 worker 的启动** |

cProfile（250 方法，161.7 s）：`re.Pattern.match` 20.1 s、`re._compile` 17.2 s
（433 k 次动态编译）、`_mask_scan` 9.2 s、`re.sub` 6.2 s、`re.search` 5.3 s、
`_rename_locals` 30.7 s cum、`_hetero_vetoed` 22.9 s cum、`_analyze` 45.4 s cum。

**判读**：GIL 之争其实是个次级问题——真正的账本是「每进程重复 130 s / 1 GB」
与「78% 时间在文本 pass」。前者 Rust 帮助巨大，后者 Rust 要在 pass 边界上
逐条迁移，而不是重写 lifter。

---

## 1. 对四个目标的可行性判断

| 目标 | 判断 | 依据 |
|---|---|---|
| **绕 GIL（用线程替进程池）** | **不成立，除非 lift 搬进 Rust** | 非 profile 的 400 方法中 99.7% 时间在 Python 字节码/regex/str，持 GIL；线程只会串行化。进程池是当前唯一正确的并行手段 |
| **避免多次初始化 Metadata** | **成立，且收益最大** | 130 s/进程 × N；小 fixture 里占 95% wall。Rust/mmap 快照可做到「一次生成，N 进程只读映射，~50 ms 挂载」 |
| **避免 Python 类头部内存** | **成立，但不一定需要 Rust** | `__slots__` + `array('I')` 直接 483 MB → ~190 MB；Rust SoA 再到 ~50 MB。前者 1–2 天、零语义风险 |
| **加速运行** | **成立，但要按 pass 迁移** | 78% 在 `dec/` 文本 pass。整体 Rust 重写 = 6–12 人月且要 byte-identical，风险远大于收益 |

**关于「Rust 重写 decompiler」的成本**：`il2cpp/` 47 k LOC（lifter 20 k、
dec 17 k、其余 emitter/runtime）。这些代码的价值不在算法而在**累积的
"证明-否则拒绝"规则与 pass 顺序**（CLAUDE.md 里 80+ 条硬不变量、1,400+ 测试、
`tests/goldens_review84.json` 64 个哈希黄金体）。逐字对齐的移植属
6–12 人月、且收敛风险高。**不作为第一阶段**。

---

## 2. 分阶段方案

### P0 — 基线入库（0.5 天，已完成大半）

* `out/_perf/{measure_load,lift_prof,phase_split}.py` 三个只读测量脚本；
  把结果写进 `validation_reports/perf/`（load.json 已生成）。
* `cli.py` 的 `--workers` 日志增加每 worker 的 `load_ms / rss_mb / eh_state`，
  让「启动占比」在每次构建里可见（现在只能靠猜）。

### P1 — 纯 Python 止血（3–5 天，零 Rust，零语义风险）★ 先做

| 改动 | 目标 | 预期 |
|---|---|---|
| 1. 注册扫描向量化/缓存 → 见 P2a-T1（本阶段不做，避免重复） | — | — |
| 2. 注册结果缓存 → 见 P2a-T1 | — | — |
| 3. `eh_helper_set` 证明缓存（`.warm/eh-build.json`）接入 worker 池：**parent 只读不扫**，命中则注入全部 worker；未命中则 worker 各自并行扫（与今天一致），第一个扫完的 worker 回写缓存 | 命中时省掉 N×35–110 s；未命中不引入串行死时间 | 命中：每 worker −35–110 s |
| 4. 行类 `__slots__`、`vtable` 改 `array('I')` → 见 P2a-T2 | — | — |
| 5. 302 个内联正则改模块级 `re.compile` 常量（`re` 的 512 项缓存被打穿：profile 里 `re._compile` 17.2 s / 433 k 调用 / 21 k 次真实编译） | lift CPU −8–10 % | `re._compile` 归零 |

**实测决定的一处设计修正**：最初的实现让 parent 算完证明再发 initargs，
在 2-worker / 18-body 的 scoped 构建上 **wall 反而从 179 s 涨到 274 s**
（parent 的 109 s 扫描变成了 worker 启动前的串行死时间）。因此改成
「parent 只读缓存，未命中交给 worker 并行扫 + 首个完成者回写」：
冷启动与今天等价，热启动白拿 N 次扫描。

**P1 后预期**：每 worker 冷启动 130 s → **8–12 s**；RSS 1.07 GB → **~380 MB**；
4 worker 峰值 4.3 GB → **~1.5 GB**；小 fixture 构建 140 s → **~25 s**；
full build 151.6 min → **~135 min**（lift CPU 不变，省掉启动与正则）。

### P2a — 纯 Python 数据面（3–6 天，**无新工具链**）★ 先做这个，而不是 Rust

P2 想要的东西（启动、内存、跨进程共享）**没有一项是只有 Rust 才能给的**。
按由轻到重拆成三层，每层独立可交付、可回退：

| 层 | 改动 | 依赖 | 预期 |
|---|---|---|---|
| **T1a** | `Metadata.d` / `Binary.d` 对大输入用 `mmap.mmap(ACCESS_READ)`（阈值 >16 MB，小文件/测试夹具仍走 `read()`，避免 Windows 上映射文件删不掉的坑） | 无（stdlib） | RSS −156 MB（二进制不再复制，多进程共享同一映射） |
| **T1b** | 4 个注册扫描用 `numpy.frombuffer` + `searchsorted` 向量化；**不做结果缓存**（缓存要枚举全部解析产物，漏一个就是静默错答案；向量化是同一算法、同一顺序、同谓词，安全得多） | `numpy`（可选，`HAVE_NUMPY` 探测 + 纯 Python 回退，风格同 `HAVE_ICED`/`HAVE_CAPSTONE`） | 首次加载 63 s → **2–4 s** |
| **T2** | 行模型列存化：`vtable_methods`→`array('I')`、`func_ranges`→两个 `array('Q')`、行类 `__slots__` + 按需构造（每 type 工作集几十行，用完即弃，`meta.methods` 走 `Sequence` 代理） | 无（stdlib） | RSS 1.07 GB → **≈ 450 MB**；`Metadata()` 18 s → **2–4 s** |
| **T3** | 仅当 T2 后单进程启动仍 > 5 s 才做：把解析产物序列化成紧凑快照（列 + 字符串 arena）供 worker `mmap` 共享 | 无 | 启动 → ~1–2 s |

**T1+T2+T3 合计：每进程启动 ≈ 1.5–2.5 s、RSS ≈ 350–450 MB（含 mmap 共享页）。**
对比 Rust crate 的 1–2 s / ~120 MB：启动同档，常驻内存差 2–3×，但省掉
abi3 轮子、Windows 构建矩阵、`maturin`/CI 与仓库里多一门语言。
**结论：P2 用纯 Python 做，Rust 推迟到 P3。**

### P2b — PyO3 数据面 crate（仅在 P2a 不达标时）

进入条件（任一）：T3 后每进程 RSS 仍 > 500 MB 且构建受内存限制；
或需要 **GIL-free 线程**（那就必须连 P3 一起做，单纯数据面 crate 不解决 GIL）。
形态与验收同原 P2：`mmap` + SoA + 快照，Python 侧薄壳；**不是当前默认路线**。

### P3 — 文本 pass 内核迁移（按需，每 pass 4–8 周累计）★ 提速主体

接口天然合适：每个 pass 都是 `list[str] -> list[str]`。按**实测 self time**
逐个迁移（先 `_rename_locals` / `_strip_dangling_default` 一类 token 扫描，
再 `_hetero_vetoed`、`_mask_scan`/`_sub_outside_literals`），每个 pass：

1. Rust 实现 + 同一输入上的**逐字节 diff**（全语料 299 k 方法哈希对比）；
2. 差异为零才切换；Python 版保留为 fallback/oracle；
3. 每个 pass 一条 `tests/` 单元 + sweep 对比。

预期：文本 pass 段 5–10×（Rust regex + 字节切片，无 PyObject 往返），
整体 lift CPU **−30 ~ −45 %**，4 worker full build 151.6 min → **~90 min**。
**不做** decode（0.3%）与 lifter（15%）。

### P4 — 全量 Rust lifter/dec（战略选项，默认不做）

进入条件（三者同时满足）：P3 完成后仍 > 60 min 且瓶颈落在符号执行；
已建立「全语料逐字节差异」基础设施；用户愿意投 6–12 人月。
否则维持 P2+P3。

### 分叉评估：free-threaded CPython（3.13t/3.14t）

线程真并行、共享堆、代码零改动 —— 听起来完美，但：
(1) 每对象头部/`__dict__` 开销一分不减（483 MB 照旧）；
(2) `iced_x86` 1.21 的 PyO3 轮子不支持 `Py_GIL_DISABLED`，需自建/升版；
(3) 单线程性能 −5~10 %。
**结论**：作为 P2 的 A/B 对照记录，不做主线。

---

## 3. 决策门（go / no-go）

| 门 | 条件 | 决策 |
|---|---|---|
| **G1** | T1+T2 完成：单进程启动 ≤ 12 s、RSS ≤ 500 MB | 是 → 进 T3；否 → 先查 T1/T2 实现是否漏项 |
| **G2** | T3 完成：启动 ≤ 5 s、树逐字节一致、测试全绿 | 是 → P3 按实测 self time 排序迁移；否 → 回退 T3，保留 T1/T2 |
| **G3** | P3 完成：wall ≤ 90 min、文本段收益 ≥ 3× | 是 → 评估 P4；否 → 停手，收益已兑现 |

**P2b（PyO3）只在 G2 之后仍不达标时才启动**，不作为默认路线。

**回退成本**：每阶段都是可选开关（`--native-snapshot` / `--native-passes`），
失败即关，Python 路径逐字不变。

---

## 4. 风险清单

1. **byte-identical 契约**（最高）：P2/P3 任何偏差都是回归。缓解：先做 diff
   基础设施，再改代码；`tools/gate.py sweep` + 64 golden + `MANIFEST` 哈希三闸。
2. **API 面**：行对象懒化会改变遍历/身份语义（`m is n`、`dict` key）。
   缓解：列视图 + 每方法内行缓存，不跨方法持有；审计 `meta.methods` 全部用法。
3. **构建/发布**：Windows x64 + 多 Python 版本 → abi3 + `maturin` + CI；
   仓库目前无 Rust 工程，需要 `native/` + `pyproject` 的最小骨架。
4. **iced-x86 已是 native**：别指望「Rust 解码」有收益（实测 0.3%）。
5. **收益误判**：小 fixture 上启动占 95%，大 fixture 上 lift 占 90%——
   两个痛点要用两套手段，别用一套解释。

---

## 5. 下一步（3 天可交付）— 已完成，见 §9

1. P0 收尾：`validation_reports/perf/` 落库 + `--workers` 遥测日志。
2. P1 的第 3 项（EH 缓存进 worker）与第 1 项（注册扫描向量化），
   各配一条 4-worker 计时对照（不跑全量导出，用 `--only` 一个 image）。
3. 用对照数据复核 G1，再决定 P2 的 crate 边界（只做 snapshot 还是含懒行视图）。

---

## 9. 执行结果（2026-11-18，全部实测）

commit 序列（`main`）：`d40a951` P0/P1a → `45f3d80` P1b → `e965fbc` T1a →
`2ae73ab` T1b → `e113742` T2 → `dfe62cb` P3-a → `d7617ab` P3-b → `952be78` T2b。

| 指标 | 起点 | 现在 | 手段 |
|---|---|---|---|
| 单进程加载 | 88.1 s | **30.4 s**（numpy）/ 51.6 s（回退） | mmap + 向量化扫描 + 调用点修复 |
| 私有 commit / 进程 | 1065.6 MB | **684.4 MB** | mmap + `array` 打包（−36%） |
| worker boot（`--workers` 遥测） | 115 s | **36.3 s** | 以上两项 |
| lift（400 方法均匀抽样） | 93.6 s | **37.5 s**（正则 hoist）；再 −19% mask 内核 | P1b + P3-b |
| `_structure`（语句 pass） | 73.1 s | **19.8 s** | P1b（`_analyze` 不变，归因干净） |
| 全量测试 | 7,024 | **7,048** 全绿（+24 内核 parity） | — |
| 树逐字节一致 | — | 8 次 scoped 构建全部 9/9 一致 | `tools/perf/tree_hash.py` |

**没做的，以及为什么**：

* **行类 `__slots__`（−155 MB，已实测）**：与
  `dec/entrycapture.py::_metadata_leaf_types` 冲突——该快路专门用
  `vars(record)` 复制元数据行，且设计上拒绝一切带 `__slots__` 的类。
  加 slots 会让 78 个 arena/entrycapture 测试失去模型（不是 bug，是设计冲突）。
  要做需要先让 arena 支持 slotted record，再重指测试。
* **P2a-T3（快照缓存）**：T1b/T2 把加载压到 30 s 后，快照的收益（→1–2 s）
  已不足以抵消"枚举全部解析产物"的完整性风险（漏一个字段就是静默错答案）。
  改为按 profile 继续打点（下一项见下）。
* **P4（整体 Rust 化）**：G3 未满足（lift 全量 wall 未测，但单方法中位
  13 ms、`_structure` 仍占 53%），且 P3 的边际收益仍远大于重写。

**加载里剩下的 30 s**（`tools/perf/load_profile.py --profile` 实测）：

| 项 | 耗时 | 下一步 |
|---|---|---|
| 162 次整文件 `mmap.find`（按 image 名找模块名字符串） | 11.9 s | 改为一次 `.dll\0` 扫描 + 覆盖性校验，不足则回退 |
| `scan_icall_cache` 的逐命中 vinyl 走 | 6.6 s | 尾部形态判定可移到 Python 之外或缓存 |
| `_build_method_address_map` | 9.5 s | 319 k 次指针解析，可列化 |
| `_load_metadata_registration`（type 表） | 4.7 s | `frombuffer` 批量读 |

**P3 之后还能做什么**（按实测 self time 排序）：`_analyze`（37.5%，符号执行）、
`_hetero_vetoed`（14% cum）、`_mask_scan` 已迁、`_rename_locals`（19% cum）。
下一个内核候选是 `_rename_locals` 的 token 扫描，但它是语义最密的一个 pass，
迁移前必须先把 `body_parity` 扩到"pass 边界快照"。
