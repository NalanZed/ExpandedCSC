# CLAUDE.md

## Project Overview

CSC Engine is a standalone Python library for Condition Sequence Coverage (CSC) test case generation. CSC is a coverage criterion that sits between branch coverage and full path coverage — it systematically explores condition branches while avoiding path explosion through two stopping rules: ancestor-loop matching (Condition 1) and infeasibility marking (Rule 2). Uses a Condition Case Tree (CCT) and Z3 constraint solving to generate test inputs for uncovered branches.

Extracted from PSTPV-v2, with the CCT/Node/Condition classes deduplicated from `z3_validation_runner.py` and `csc_expanded.py` into a single canonical `cct.py`.

## Environment

- **Python 3.10+** with `z3-solver>=4.15.0`
- **Java 16+** for the optional `java_bridge/` instrumentation module
- **Graphviz** (`dot` command) optional, for PNG rendering of CCT diagrams

Install: `pip install -e .`

## Architecture

```
csc_engine/
├── __init__.py          # Public API — all user-facing exports
├── cct.py               # Core: Condition, ConditionResult, Node, CCT, parse_path_info, Result
├── z3_helpers.py        # Z3 expression building (java_expr_to_z3) and constraint solving
├── execution_path.py    # Java stdout → CSC condition sequence parsing, WP substitution, replace_variables
├── java_exec.py         # Java compilation/execution via subprocess, RUNNABLE_DIR, class name parsing
└── csc.py               # High-level orchestration: sequential CSC, batch discover, batch verify

java_bridge/             # Optional Java instrumentation (Maven, compiles to fat JAR with CLI)
tests/
examples/
csc_tool.py              # All-in-one CLI: auto-instrument, compile, CSC loop — single command
```

### Key Classes

| Class | File | Role |
|-------|------|------|
| `CCT` | `cct.py` | Condition Case Tree — add paths, find uncovered branches, persist, visualize |
| `Node` | `cct.py` | Tree node — internal (has condition + left/right children) or leaf (has test cases) |
| `Condition` | `cct.py` | Frozen dataclass: line_number, condition_string, input_constraint, loop_count |
| `ConditionResult` | `cct.py` | Frozen dataclass: pairs a Condition with a boolean evaluation result |
| `Result` | `cct.py` | JSON-serializable result (status, counter_example, path_constrain) |

### CCT Tree Structure

- **Internal nodes** hold a `Condition`; **left child** = False branch, **right child** = True branch
- **Leaf nodes** hold test case identifiers (e.g., `"tc_0"`) or markers: `INFEASIBLE_MARKER` ("X"), `RANGE_EXCLUDED_MARKER`
- **Truncated leaves**: when `loop_count > MAX_LOOP_BOUND` (2), the path is cut and the remainder stored in `truncated_remainder` (shared) and `truncated_remainders` (per-test-case dict), to enable correct splitting during promotion
- **Expanded nodes**: created during bounded-range expansion, marked with `is_expanded = True`
- **Leaf nodes** store `test_inputs` dict (test_case_id → {var: value}), showing actual inputs in tree printouts and DOT visualizations

### Two CSC Modes

- **Original CSC** (`CCT(use_bounded_range=False)`): Stops exploring a branch when an ancestor with the same condition has already explored the opposite side (Condition 1 from the paper)
- **Expanded CSC** (`CCT(use_bounded_range=True, range_bound=200)`): Additionally checks if in-range Z3 solutions exist — only stops when all satisfying values fall outside `[-range_bound, range_bound]`

### Python → Z3 Bridge

Java-like boolean expressions are converted to Z3 via `java_expr_to_z3()`:
- `&&` → `And`, `||` → `Or`, `!` → `Not`
- `int` → `BitVec(32)`, `float/double` → `Real`, `boolean` → `Bool`
- Char literals `'c'` → `BitVecVal(ord(c), 32)`
- Type casts `(int)`, `(long)`, etc. are stripped before conversion

### Execution Path Format

The Python side parses stdout from Java programs instrumented with `Instrumenter.addPrintStmt()`. Recognized patterns:
```
Function input <type> parameter <name> = <value>
<var> = <value>, current value of <var>: <actual>
Evaluating if condition: <cond> is evaluated as: <true|false>
Entering loop with condition: <cond> is evaluated as: true
Exiting loop, condition no longer holds: <cond> is evaluated as: false
PARAM_MAP: <callerVar> -> <calleeParam>, current value of...
RETURN_VALUE: <method>() = <expr>, current value of return_value : ...
NP detecting: <var> = <true|false>
REP                          # danger flag marker
```

## Common Usage

```python
from csc_engine import CCT, Condition, ConditionResult, parse_path_info
from csc_engine import generate_tcs_by_csc, batch_discover
from csc_engine.execution_path import replace_variables, execution_path_2_csc_path

# Build a CCT from execution traces
cct = CCT(use_bounded_range=True, range_bound=200)
csc_path = ["n <= 1,False,!(n <= 1),1", "i > 1,True,i > 1,1"]
cct.add_sequence(parse_path_info(csc_path), "tc_0")

# Find first uncovered branch
target = cct.check_for_csc({"n": "int", "return_value": "int"})

# Visualize
cct.save_dot("tree.dot")  # renders tree.png if Graphviz installed

# High-level orchestration
result = generate_tcs_by_csc(program, session_id="my_run")
branches = batch_discover(program, session_id="my_run")
```

## Important Notes

- `Condition.__eq__` and `__hash__` are based ONLY on `(condition_string, loop_count)` — line_number and input_constraint are excluded for CCT traversal purposes
- `parse_path_info()` expects format: `'condition_str,result_bool,input_constraint,loop_count'` — 4 comma-separated fields. Outer parens stripped with balanced matching (won't mangle `!(x < 0)`)
- `trans_2_csc_condition()` normalizes negated conditions: `!(cond),True` → `cond,False` — this ensures auto-instrumented else-branch conditions map to the same CCT nodes as if-branch conditions
- CCT persistence uses Python pickle with backward-compat upgrade for old nodes (`_upgrade_node`). Config (`use_bounded_range`, `range_bound`) is preserved across save/load
- Session isolation via `csc_tmp/{session_id}/{ClassName}/`; runtime artifacts in `dataset/runnable/`
- `add_sequence()` applies MAX_LOOP_BOUND truncation by default; pass `skip_truncation=True` to bypass. Accepts optional `test_inputs` dict for storing actual parameter values on leaf nodes
- `trans_2_csc_condition()` raises `ValueError` on unrecognized input (callers should pre-filter with `contains_condition_expr()`)
- `_insert_main_method()` uses brace-depth tracking to correctly handle nested classes
- The Java bridge is optional — the Python CSC engine works standalone with any path data source
- **All-in-one CLI:** `python3 csc_tool.py <file.java>` auto-instruments, compiles, and runs the full CSC loop. Requires `java_bridge/` JAR built: `cd java_bridge && mvn clean package`
- Example Java fixture: `examples/sample_programs/LargestProperDivisor.java` (compiled + executed in tests)
