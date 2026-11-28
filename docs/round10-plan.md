# Round 10 plan — 语义错误优先（2026-11-21）

## 0. 北极星与口径

沿用 `docs/quality.md`：可重编译（syntax 硬门 0，binding advisory）+ 源码相似度。
每个数字必须注明树/提交身份。本轮证据全部来自隔离 worktree `_qg_head`
@ main `c7b78b7`，两棵 HEAD 现编树：unitask 49 镜像 / 23756 bodies、
survivors 75 镜像 / 80091 bodies（均 0 failed / 0 fallback）。
gate：`PYTHONHASHSEED=0 python -m pytest -q -m "not game"` →
`tools/quality_gate.py`（advisory）→ `tools/gate.py parse` → 真实 Roslyn 编译门。

**新增口径警告（2026-11-21 晚）**：HEAD 全量 limbus 树（161 顶层镜像 /
36,457 `.cs`）与 `quality_baseline.json` 记录时用的 dated 树（2 顶层镜像 /
24,789 `.cs`）**population 不同**，其 structural 三行 WARN
（structured 18.27 vs 21.57、undef 0.254 vs 0.251、avg_lines 247.6 vs 201.9）
是跨口径比较，**无效、不得当作回归**。limbus 的结构数字要比较必须先按同一镜像集
重建。unitask / survivors 的 HEAD 树是全量现编、与基线同口径，其数字有效。

## 1. 为什么第十轮队首变了

round 9 的队列（形状 C、head-glue 残余）在本轮取证后**降级**：
反汇编证实存在会产出**错误行为**的缺陷，且信息完整可修。

| 证据 | 性质 | 规模 |
|---|---|---|
| foreach `_currentValue` 在 `MoveNext()` 前读、循环体内多一次 `MoveNext()`；native 顺序正确 | **真实语义错误** | survivors ≥10 处 |
| async 跨 await hoist 字段被绑成 builder / task；native 读的确是 hoist 字段 | **真实语义错误** | 3 处已复核（SandboxMain、ExceptionExamples、CancellationTokenExtensions） |
| `PlayerLoopHelper` 边界检查 + throw 被吞；native 完整存在 | **真实语义错误** | 1 处（unitask） |
| EH4 未绑定 `obj7` + 空 try/finally | 真实输出错误 | unitask 实例 |
| `for` 循环旋转成 `do/while+break`，`_for_sugar` 只认 `while` | 形态可修 | 27 方法（survivors） |
| 泛型 `T[]` 返回值局部未消费已证明的 instantiation | 可修接线 | 宽 178/280（窄 17/25） |
| `<object>` 伪造 / `T[]` / 源码局部名 / stub body | 部分物理不可判定 | 137/379、6209/7532 |

完整证据：`validation_reports/defect-atlas-r9.md`、
`recoverability-analysis.md`、`while-to-for-analysis.md`、
`async-generic-recovery.md`、`async-final-findings.md`、
`native_*.json`（全在 `_qg_head`，未提交到主仓）。

## 2. 已排序队列（本轮只做 1–5）

### 优先级 1 — async 状态机字段错绑（3 处证人）
- 证人：`SandboxMain.cs:3266` `DelayFrame(this.__t__builder, ...)`；
  `ExceptionExamples.cs:429` `SetResult(this.__t__builder)`；
  `CancellationTokenExtensions.cs:284` `obj23.task.source.Cancel()`。
- native：`0x18029fecf mov esi,[rdi+20h]`（=`<loop>5__2`）→ `mov edx,esi` →
  `call DelayFrame`；`0x1802a4673 mov edx,[rdi+20h]`（=taskIndex）；
  `0x180f4cc5a mov rcx,[rbx+20h]`（=cts）。
- 动作：找到 `[this+off]` 字段读取被替换成 builder/task 的绑定点，要求
  "字段偏移 ↔ 元数据字段名"的证明；三处全部修正且不得误伤正常绑定。
- 闸门：三处输出与 native 一致；portable suite 无回归；不得靠 monkeypatch pin。

### 优先级 2 — foreach 枚举器错位（≥10 处）
- 证人：`SkillManager.UpdateSkillEndTime`（SkillManager.cs:243）：
  `_currentValue` 在循环外读、体内多一次 `MoveNext()`。
- native：`call MoveNext; test al; je exit; mov rdi,[rsp+50h]`（顺序正确）。
- 动作：回边 phi / Current 读取位置；覆盖 ≥10 处同类语句。
- 闸门：10 处全部修正；`DropBox` 的 phi 双份累加可保留（忠实）。

### 优先级 3 — 循环边界与 throw 丢失
- 证人：`PlayerLoopHelper.FindLoopSystemIndex`（PlayerLoopHelper.cs:192）
  `do{...}while(true); return num1;`。
- native：`cmp/jge` + 完整异常构造序列存在。
- 动作：循环退出后的 throw 块必须结构化，不能被当成循环内 break 吞掉。

### 优先级 4 — `_for_sugar` 覆盖循环旋转（27 方法）
- 证人：`PowerUpAttributeUpgrade.Start` 的 `do{...if(num3+1>=num1)break;num3+=1;}while(...)`；
  native init/cond/step 三要素完整。
- 证据要求：入口跳过条件、上界循环内无写、计数器仅回边写、phi 副本同一来源、
  互补边界、continue 语义。`_for_sugar`（highlevel.py:2054）扩展，不能一律改 do/while。

### 优先级 5 — 泛型 `T[]` 返回值局部接线
- 证人：`RegistryKey.InternalGetSubKeyNamesCore` 的 `T[] valueArray1`。
- 探针：`_subst_closed(T[], class_args=[char]) → char[]`；
  `Rent` 的 `_call_instantiation_args` 已返回 `([(144,2147680256)], None)`；
  但 `_hint_inst_args` 只喂实参声明（`values.py:428-440`），返回值局部不走。
- 动作：让返回值局部消费刚证明的 instantiation，带生命周期边界，不跨后续调用泄漏。

### 本轮明确不做
`<object>` 无 identity 的精确 T（多 sibling 同基链物理不可判定）；开放泛型定义 body
（`addr==0`）；279 个未恢复 MoveNext 的批量恢复（单独一轮）；形状 C / head-glue 残余；
`ARRAY 0x14`/`PTR 0x0f`（C# 不可表达且有意 decline）。

## 3. 工作流与纪律（全体成员必须遵守）

1. **测量先行**：写代码前用 census / native 探针确认 population；先证据后源码。
2. **局部优先**：单方法 re-lift → 新写的 portable pin → 局部 fixture 树；全量 Limbus 导出
   只有队长批准后才做。
3. **写入原子**：内容在内存构造、`ast.parse` 通过、UTF-8 LF、末尾无 CR、一次写盘。
4. **pin 必须因源码回退而失败**：整族 pin 在任务 Scope 里一开始声明；不得 monkeypatch；
   pin 要写明反例（"造出来，或证明不可达"）；后加的守卫必须有自己的 pin。
5. **成员禁止** `git commit/commit-tree/update-ref/rebase/checkout <sha>/reset`；
   禁止运行完整 portable suite（队长在隔离 worktree 做）；禁止改别人的 inScope 文件。
6. **等待用** `job_output(wait=true)` 或 `Start-Sleep`，不空轮询；不要调用 `agent_teams_status`。
7. **每修一项即提交**（队长做）；数字带树/提交；不同口径并列注明不相加。
8. 团队处于 escalated 时不要自行扩复核循环；由队长建一个有据的修复周期。
9. 复核必须点名假设性反例，不能只重复成员的自测；docstring 声称的事实代码不 enforce
   视为缺陷。

## 4. 完成标准

- 优先级 1–5 每项：源码/导出/native 三方对比，pin 因源码回退失败，commit。
- 隔离 worktree 最终 gate：portable suite 全绿（不低于 7076 passed / 0 failed）、
  compileall 0、tree 干净、`quality_gate.py` 无 WARN 增幅（advisory 人工判读）。
- 交接文档 `docs/round10-backlog.md`：产出表、被测量杀掉的项、计数口径、下一轮队列。

## 5. 人员

全部**新成员**（不复用 r9），模型渠道 `opencodego/hy4-flash-free`：
`async-fixer`、`foreach-fixer`、`loop-fixer`、`generic-fixer`、`rev-a`、`rev-b`。
低并发 ≤4 重活；复核与实现不得同一人。.subagent 不结束以防丢工作。
