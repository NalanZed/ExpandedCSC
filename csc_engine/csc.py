"""
CSC (Condition Sequence Coverage) orchestration.

High-level functions that drive the CSC test case generation loop:
  1. generate_tcs_by_csc() — sequential CSC: find one branch, Z3-solve for inputs
  2. batch_discover() — Phase 1: find ALL uncovered branches at once
  3. batch_verify_and_merge() — Phase 3: parallel execute + CCT merge + verify

These are the main entry points that Python applications should use.
"""

import json
import logging
import os
import re
import subprocess
import time
from typing import List, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

from .cct import CCT, Condition, ConditionResult, Result, CCT_NOT_INITIALIZED, parse_path_info
from .z3_helpers import (
    java_expr_to_z3, solver_check_z3, parse_result,
    add_value_constraints, remove_type_transfer_stmt_in_expr,
)
from .logging_setup import add_file_handler

logger = logging.getLogger("csc_engine.csc")
from .execution_path import (
    execution_path_2_csc_path, update_D_with_execution_path,
    replace_variables,
)
from .java_exec import parse_top_level_md_def, parse_class_name, RUNNABLE_DIR

# ---------------------------------------------------------------------------
# Execution path parsing (low-level, consumed by batch verify)
# ---------------------------------------------------------------------------

def parse_execution_path(execution_output: str) -> List[str]:
    """Extract execution path lines from instrumented Java program stdout."""
    lines = execution_output.splitlines()
    execution_path = []
    for line in lines:
        if ("current value" in line or "Entering loop" in line or
            "Exiting loop" in line or "Evaluating if condition" in line or
            "Return statement" in line or "Function input" in line or
            "Entering forloop" in line or "Exiting forloop" in line or
            ("Under condition" in line and "true" in line) or
            "REP" in line or "NP detecting: " in line or
            "PARAM_MAP:" in line or "RETURN_VALUE:" in line):
            execution_path.append(line)
    return execution_path


def exist_flag_in_path(execution_path: List[str]) -> bool:
    """Check if the danger REP flag appears in the execution path."""
    for step in execution_path:
        if step.startswith("REP"):
            return True
    return False



def get_ct_from_execution_path(execution_path: List[str]) -> str:
    """Build the path constraint Ct from an execution path by walking in reverse."""
    ct = ""
    param_mappings = {}

    for step in execution_path:
        if "PARAM_MAP:" in step:
            param_match = re.search(r"PARAM_MAP: (.*?) -> (.*?), current value of.*", step)
            if param_match:
                param_mappings[param_match.group(2).strip()] = param_match.group(1).strip()

    for step in reversed(execution_path):
        if "Evaluating if condition" in step:
            condition_match = re.search(r"Evaluating if condition: (.*?) is evaluated as: (.*?)", step)
            if condition_match:
                if_condition = condition_match.group(1).strip()
                if_condition = remove_type_transfer_stmt_in_expr(if_condition)
                ct = f"{ct} && {if_condition}"
        elif "Entering loop" in step:
            condition_match = re.search(r"Entering loop with condition: (.*?) is evaluated as: true", step)
            if condition_match:
                ct = f"{ct} && {condition_match.group(1).strip()}"
        elif "Entering forloop" in step:
            condition_match = re.search(r"Entering forloop with condition: (.*?) is evaluated as: true", step)
            if condition_match:
                ct = f"{ct} && {condition_match.group(1).strip()}"
        elif "Exiting loop" in step:
            condition_match = re.search(r"Exiting loop, condition no longer holds: (.*?) is evaluated as: false", step)
            if condition_match:
                ct = f"{ct} && !{condition_match.group(1).strip()}"
        elif "Exiting forloop" in step:
            condition_match = re.search(r"Exiting forloop, condition no longer holds: (.*?) is evaluated as: false", step)
            if condition_match:
                ct = f"{ct} && !{condition_match.group(1).strip()}"
        elif "current value" in step:
            assignment_match = re.search(r"(.*?) = (.*?), current value of (.*?): (.*?)$", step)
            if assignment_match:
                ct = replace_variables(ct, assignment_match.group(1).strip(), assignment_match.group(2).strip())
        elif "Under condition" in step:
            cond_match = re.search(r"Under condition (.*) = (.*), condition is : (.*)", step)
            if cond_match:
                ct = replace_variables(ct, cond_match.group(1).strip(), cond_match.group(2).strip())
        elif "NP detecting: " in step:
            np_match = re.search(r"NP detecting: (.*) = (.*)", step)
            if np_match:
                ct = replace_variables(ct, np_match.group(1).strip(), np_match.group(2).strip())
        elif "PARAM_MAP:" in step:
            param_match = re.search(r"PARAM_MAP: (.*?) -> (.*?), current value of.*", step)
            if param_match:
                ct = replace_variables(ct, param_match.group(2).strip(), param_match.group(1).strip())

    for callee_param, caller_var in param_mappings.items():
        ct = replace_variables(ct, callee_param, caller_var)

    return ct.strip().strip("&&")


def keep_throwing_tcs_until_no_more(current_ct: str, new_d: str,
                                     var_types: dict, var_values: dict,
                                     cur_num: int = 0, max_num: int = 10) -> List[str]:
    """Recursively find additional counterexample test cases by excluding previous ones."""
    if cur_num > max_num:
        return ["TOO_MANY_ERROR==1"]
    tcs = []
    tc = ""
    for var, val in var_values.items():
        if var in var_types:
            tc = f"{tc} && {var} == {val}"
    tc = tc.strip().strip("&&").strip()
    tcs.append(tc)
    T_and_Ct_minus_tc = f"({current_ct}) && !({tc})"
    newT_and_Ct_and_not_D = f"({T_and_Ct_minus_tc}) && !({new_d})"
    newT_and_Ct_and_not_D = add_value_constraints(newT_and_Ct_and_not_D, var_types)
    z3_expr = java_expr_to_z3(newT_and_Ct_and_not_D, var_types)
    solver_result = solver_check_z3(z3_expr, var_types)
    if solver_result == "OK":
        return tcs
    else:
        new_var_values = parse_result(solver_result)
        tmp_tcs = keep_throwing_tcs_until_no_more(
            T_and_Ct_minus_tc, new_d, var_types, new_var_values, cur_num + 1, max_num)
        tcs.extend(tmp_tcs)
    return tcs


# ---------------------------------------------------------------------------
# CSC directory management
# ---------------------------------------------------------------------------

CSC_TMP_BASE = "csc_tmp"


def _get_cct_path(class_name: str, session_id: str = "default") -> str:
    """Get the CCT pickle file path for a given class and session."""
    class_dir = f"{CSC_TMP_BASE}/{session_id}/{class_name}"
    os.makedirs(class_dir, exist_ok=True)
    return f"{class_dir}/{class_name}_cct.pkl"


def _load_or_create_cct(class_name: str, session_id: str = "default",
                         use_expanded: bool = False, range_bound: int = 200,
                         debug: bool = False) -> CCT:
    """Load existing CCT from disk or create a new one."""
    cct_path = _get_cct_path(class_name, session_id)
    cct = None
    if os.path.exists(cct_path):
        cct = CCT.load_from_file(cct_path)
    if cct is None:
        cct = CCT(use_bounded_range=use_expanded, range_bound=range_bound,
                  debug=debug)
    return cct


def _save_cct(cct: CCT, class_name: str, session_id: str = "default"):
    """Save CCT to disk and render DOT/PNG."""
    add_file_handler(session_id, class_name)
    cct_path = _get_cct_path(class_name, session_id)
    cct.save_to_file(cct_path)
    cct.save_dot(cct_path.replace('.pkl', '.dot'))


# ---------------------------------------------------------------------------
# Sequential CSC: one branch at a time
# ---------------------------------------------------------------------------

def generate_tcs_by_csc(program: str, session_id: str = "default",
                         use_expanded: bool = False) -> Result:
    """Find the next uncovered branch in the CCT and Z3-solve for inputs.

    This is the sequential CSC entry point — call this repeatedly until
    it returns status 5 (CCT_FULL) or 6 (CCT_NOT_INITIALIZED).

    Args:
        program: Java source code string.
        session_id: Session ID for CCT persistence isolation.
        use_expanded: Enable expanded CSC (bounded range gate).

    Returns:
        Result with status:
          0 = SAT (test case found, counter_example contains Z3 model)
          1 = INFEASIBLE (branch UNSAT, marked in CCT)
          5 = CCT_FULL (all branches covered)
          6 = CCT_NOT_INITIALIZED (need bootstrap execution first)
    """
    class_name = parse_class_name(program)
    var_types = parse_top_level_md_def(program)

    cct = _load_or_create_cct(class_name, session_id, use_expanded)
    cct.print_tree()

    condition_results = cct.check_for_csc(var_types if use_expanded else None)

    if condition_results:
        new_path = cct.construct_path_constraint(condition_results)
        logger.debug("Path constraint: %s", new_path)
        new_path = add_value_constraints(new_path, var_types)
        z3_expr = java_expr_to_z3(new_path, var_types)
        solver_result = solver_check_z3(z3_expr, var_types)

        if solver_result == "OK":
            cct.mark_infeasible(condition_results)
            r = Result(1, "", "")
        else:
            r = Result(0, solver_result, "")
    elif cct.root is None:
        r = Result(CCT_NOT_INITIALIZED, "", "")
    else:
        r = Result(5, "", "")

    _save_cct(cct, class_name, session_id)
    return r


# ---------------------------------------------------------------------------
# Batch CSC: Phase 1 — Discover all uncovered branches
# ---------------------------------------------------------------------------

def batch_discover(program: str, session_id: str = "default",
                    use_expanded: bool = False) -> dict:
    """Phase 1: Find ALL uncovered branches in the CCT and Z3-solve for inputs.

    Returns:
        dict with keys:
          status: "ok"
          branches: list of {idx, inputs, debug_path}
          cct_full: bool — True if CCT has no uncovered branches
    """
    class_name = parse_class_name(program)
    var_types = parse_top_level_md_def(program)

    cct = _load_or_create_cct(class_name, session_id, use_expanded)
    cct.print_tree()

    branches = cct.discover_all_uncovered(var_types if use_expanded else {})

    _save_cct(cct, class_name, session_id)

    return {
        "status": "ok",
        "branches": branches,
        "cct_full": len(branches) == 0 and cct.root is not None,
    }


# ---------------------------------------------------------------------------
# Batch CSC: Phase 3 — Parallel execute + merge + verify
# ---------------------------------------------------------------------------


def _insert_main_method(program: str, main_method: str) -> str:
    """Insert a main method into a Java class before its closing brace.

    Tracks brace depth from the top of the file and inserts before the first
    closing brace at depth 0. This correctly handles nested classes.
    """
    lines = program.split('\n')
    depth = 0
    insert_at = None
    for i, line in enumerate(lines):
        stripped = line.strip()
        if '{' in stripped:
            depth += stripped.count('{')
        if '}' in stripped:
            depth -= stripped.count('}')
            if depth == 0 and insert_at is None:
                insert_at = i
        if depth < 0:
            break
    if insert_at is not None:
        main_lines = main_method.split('\n')
        for j, ml in enumerate(main_lines):
            lines.insert(insert_at + j, ml)
    return '\n'.join(lines)


def _compile_and_execute_single(program: str, main_method: str,
                                 session_id: str, thread_id: int,
                                 timeout_seconds: int = 30):
    """Compile and execute one instrumented program. Thread-safe.

    Returns (execution_path, test_input_str, stdout_output, classname).
    """
    classname = parse_class_name(program)
    thread_dir = f"{RUNNABLE_DIR}/{session_id}/t{thread_id}"
    os.makedirs(thread_dir, exist_ok=True)
    file_path = f"{thread_dir}/{classname}.java"

    runnable = _insert_main_method(program, main_method)
    with open(file_path, "w") as f:
        f.write(runnable)

    compile_result = subprocess.run(
        ["javac", file_path], check=False,
        capture_output=True, text=True, timeout=timeout_seconds)
    if compile_result.returncode != 0:
        raise RuntimeError(f"Compilation failed: {compile_result.stderr}")

    exec_result = subprocess.run(
        ["java", "-cp", thread_dir, classname],
        capture_output=True, text=True, timeout=timeout_seconds)

    execution_output = exec_result.stdout or ""
    stderr_output = exec_result.stderr or ""

    if stderr_output and "Exception" in stderr_output:
        raise RuntimeError(f"Java execution exception: {stderr_output}")

    execution_path = parse_execution_path(execution_output)
    test_inputs = []
    for step in execution_path:
        match = re.search(r"Function input \w+ parameter (\w+) = (.+)", step)
        if match:
            test_inputs.append(f"{match.group(1)}={match.group(2)}")
    test_input_str = ", ".join(test_inputs) if test_inputs else None

    return execution_path, test_input_str, execution_output, classname


def batch_verify_and_merge(program: str, T: str, D: str,
                            branches: List[dict], var_types: dict,
                            session_id: str = "default",
                            use_expanded: bool = False,
                            max_workers: int = 4) -> List[dict]:
    """Phase 3: Parallel compile+execute, sequential CCT merge + Z3 verify.

    Args:
        program: Base program with print instrumentation (no main method).
        T: Precondition string (e.g., "true").
        D: Danger condition string (e.g., "divisor != 0").
        branches: List of dicts with keys 'idx' and 'main_method'.
        var_types: Dict of variable name -> type.
        session_id: Session ID for temp directory isolation.
        use_expanded: Enable expanded CSC mode.
        max_workers: Number of parallel threads for compile/execute.

    Returns:
        List of result dicts with: idx, status, path_constraint,
        counterexample, exec_time_ms, verify_time_ms.
    """
    class_name = parse_class_name(program)
    input_vars = list(var_types.keys())

    cct = _load_or_create_cct(class_name, session_id, use_expanded)

    results = []
    results_lock = threading.Lock()

    # --- Phase 3a: Parallel compile and execute ---
    exec_data = {}

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {}
        for branch in branches:
            idx = branch["idx"]
            main_method = branch["main_method"]
            fut = executor.submit(
                _compile_and_execute_single,
                program, main_method, session_id, idx
            )
            futures[fut] = idx

        for fut in as_completed(futures):
            idx = futures[fut]
            try:
                execution_path, test_input_str, exec_output, cn = fut.result()
                with results_lock:
                    exec_data[idx] = (execution_path, test_input_str, exec_output)
            except Exception as e:
                logger.error("  [BATCH] Error executing branch %d: %s", idx, e)
                with results_lock:
                    results.append({
                        "idx": idx, "status": -2,
                        "counterexample": str(e),
                        "path_constraint": "",
                        "exec_time_ms": 0, "verify_time_ms": 0,
                    })

    # --- Phase 3b: Sequential merge into CCT + verify ---
    for idx in sorted(exec_data.keys()):
        execution_path, test_input_str, exec_output = exec_data[idx]

        # Build CSC path and update CCT
        csc_path = execution_path_2_csc_path(execution_path, input_vars)
        if csc_path:
            condition_results_sequence = parse_path_info(csc_path)
            cct.add_sequence(condition_results_sequence, "checked")

        # Z3 verification
        is_safe_path = not exist_flag_in_path(execution_path)
        current_ct = get_ct_from_execution_path(execution_path)
        if current_ct == "":
            current_ct = "true"

        verify_time_ms = 0
        solver_result = ""

        if not is_safe_path:
            new_d = update_D_with_execution_path(D, execution_path, input_vars)
            negated_d = f"!({new_d})"
            logic_expr = f"({T}) && ({current_ct}) && ({negated_d})"
            logic_expr = add_value_constraints(logic_expr, var_types)
            z3_expr = java_expr_to_z3(logic_expr, var_types)
            verify_start = time.time()
            solver_result = solver_check_z3(z3_expr, var_types)
            verify_time_ms = int((time.time() - verify_start) * 1000)
        else:
            new_d = "true"

        if solver_result == "" or solver_result == "OK":
            status = 0
            counterexample = ""
        else:
            result_dict = parse_result(solver_result)
            tcs = keep_throwing_tcs_until_no_more(
                current_ct, new_d, var_types, result_dict, 0)
            tcs_str = ";".join(tcs)
            status = 2
            counterexample = tcs_str

        results.append({
            "idx": idx, "status": status,
            "path_constraint": current_ct,
            "counterexample": counterexample,
            "exec_time_ms": 0, "verify_time_ms": verify_time_ms,
        })

    _save_cct(cct, class_name, session_id)
    return results
