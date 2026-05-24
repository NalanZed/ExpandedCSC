"""
Execution path parsing and conversion to CSC condition sequences.

Parses the stdout output from instrumented Java programs (print statements
injected by ExecutionPathPrinter) into CSC condition sequences, and resolves
variable assignments along execution paths (Weakest Precondition substitution).
"""

import re
import logging
from typing import List

logger = logging.getLogger("csc_engine.execution_path")


def contains_condition_expr(step: str) -> bool:
    return ("Evaluating if condition" in step or "Entering loop" in step or
            "Exiting loop" in step or "Entering forloop" in step or
            "Exiting forloop" in step or "Under condition" in step)


def _norm_condition(cond_str: str, result: str) -> tuple:
    """Normalize a condition+result pair to canonical form.

    If cond is '!(X)', normalize to 'X' with flipped result.
    Also strips balanced outer parentheses.

    Returns (condition_string, result_str).
    """
    cond = _remove_type_transfer(cond_str.strip())
    result_str = result.strip().lower()

    # Normalize !(X) -> X with flipped result
    while cond.startswith('!(') and cond.endswith(')'):
        inner = cond[2:-1]
        if _is_balanced_parens(inner):
            cond = inner
            result_str = 'false' if result_str == 'true' else 'true'
        else:
            break

    # Strip balanced outer parens
    cond = _strip_balanced_outer_parens(cond)
    return cond, result_str


def _is_balanced_parens(s: str) -> bool:
    """Check if string has balanced parentheses."""
    depth = 0
    for ch in s:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        if depth < 0:
            return False
    return depth == 0


def _strip_balanced_outer_parens(s: str) -> str:
    """Remove balanced outer parentheses only."""
    s = s.strip()
    while s.startswith('(') and s.endswith(')') and _is_balanced_parens(s[1:-1]):
        s = s[1:-1]
    return s


def trans_2_csc_condition(step: str) -> str:
    """Convert an execution path step into a CSC condition string.

    Uses the actual evaluation result from the trace. Format:
    'condition_string,True' or 'condition_string,False'

    Negated conditions from auto-instrumented else blocks (e.g., '!(x < 0)')
    are normalized to their positive form with flipped result.
    """
    condition = ""
    if "Evaluating if condition" in step:
        condition_match = re.search(r"Evaluating if condition: (.*?) is evaluated as: (.*?)$", step)
        if condition_match:
            raw_condition = condition_match.group(1).strip()
            raw_result = condition_match.group(2).strip()
            condition, result = _norm_condition(raw_condition, raw_result)
            condition = f"{condition},{result.capitalize()}"
    elif "Entering loop" in step:
        condition_match = re.search(r"Entering loop with condition: (.*?) is evaluated as: true", step)
        if condition_match:
            raw_condition = condition_match.group(1).strip()
            condition, _ = _norm_condition(raw_condition, 'true')
            condition = f"{condition},True"
    elif "Entering forloop" in step:
        condition_match = re.search(r"Entering forloop with condition: (.*?) is evaluated as: true", step)
        if condition_match:
            raw_condition = condition_match.group(1).strip()
            condition, _ = _norm_condition(raw_condition, 'true')
            condition = f"{condition},True"
    elif "Exiting loop" in step:
        condition_match = re.search(r"Exiting loop, condition no longer holds: (.*?) is evaluated as: false", step)
        if condition_match:
            raw_condition = condition_match.group(1).strip()
            condition, _ = _norm_condition(raw_condition, 'false')
            condition = f"{condition},False"
    elif "Exiting forloop" in step:
        condition_match = re.search(r"Exiting forloop, condition no longer holds: (.*?) is evaluated as: false", step)
        if condition_match:
            raw_condition = condition_match.group(1).strip()
            condition, _ = _norm_condition(raw_condition, 'false')
            condition = f"{condition},False"
    if condition == "":
        raise ValueError(f"Unrecognized condition step format: {step!r}")
    return condition


def _remove_type_transfer(expr: str) -> str:
    return expr.replace("(long)", "").replace("(int)", "").replace("(short)", "").replace("(byte)", "").replace("(char)", "")


def replace_variables(current_condition: str, variable: str, new_value: str) -> str:
    pattern = rf'\b{re.escape(variable)}\b'
    return re.sub(pattern, str(new_value), current_condition)


def update_D_with_execution_path(D: str, execution_path: List[str],
                                  input_vars: List[str]) -> str:
    """Resolve variable assignments along an execution path (WP substitution).

    Walks the execution path in reverse to substitute variable values,
    handling PARAM_MAP cross-method bindings, condition assignments,
    NP detection, and function inputs.
    """
    if "return_value" in D:
        D = replace_variables(D, "return_value", "(return_value)")
    D = D.replace("(char)", "").replace("(long)", "").replace("(int)", "").replace("(double)", "")
    newd = D

    param_mappings = {}
    for step in execution_path:
        if "PARAM_MAP:" in step:
            param_match = re.search(r"PARAM_MAP: (.*?) -> (.*?), current value of.*", step)
            if param_match:
                param_mappings[param_match.group(2).strip()] = param_match.group(1).strip()

    for step in reversed(execution_path):
        variable = None
        value = None
        if "current value" in step or "Function input" in step or "Under condition" in step or "NP detecting: " in step:
            assignment_match = re.search(r"(.*?) = (.*?), current value of (.*?): (.*?)$", step)
            condition_assignment_match = re.search(r"Under condition (.*) = (.*), condition is : (.*)", step)
            NP_match = re.search(r"NP detecting: (.*) = (.*)", step)
            if assignment_match:
                variable = assignment_match.group(1).strip()
                value = assignment_match.group(2).strip()
            elif condition_assignment_match:
                variable = condition_assignment_match.group(1).strip()
                value = condition_assignment_match.group(2).strip()
            elif NP_match:
                variable = NP_match.group(1).strip()
                value = NP_match.group(2).strip()
            else:
                continue
            newd = replace_variables(newd, variable, value)
        elif "PARAM_MAP:" in step:
            param_match = re.search(r"PARAM_MAP: (.*?) -> (.*?), current value of.*", step)
            if param_match:
                callee_param = param_match.group(2).strip()
                caller_var = param_match.group(1).strip()
                newd = replace_variables(newd, callee_param, caller_var)

    for callee_param, caller_var in param_mappings.items():
        newd = replace_variables(newd, callee_param, caller_var)

    for input_var in input_vars:
        if f"__{input_var}__" in newd:
            newd = replace_variables(newd, f"__{input_var}__", input_var)

    return newd.strip().strip("&&")


def execution_path_2_csc_path(execution_path: List[str], vars: List[str]) -> List[str]:
    """Convert a raw execution path into a CSC condition sequence with WP constraints.

    Each output element has format:
    'condition_string,result_bool,input_constraint,loop_count'

    The input_constraint is the WP-derived constraint on initial inputs.
    """
    csc_path = []
    for i in range(len(execution_path)):
        step = execution_path[i]
        if contains_condition_expr(step):
            condition = trans_2_csc_condition(step)
            onlycondition = condition.split(",")[0]
            pre_execution_path = execution_path[:i]
            low_level_con = update_D_with_execution_path(onlycondition, pre_execution_path, vars)
            split_condition = condition.split(",")[0].strip().strip("()")
            split_status = condition.split(",")[1]
            condition = f"{split_condition},{split_status}"
            condition = f"{condition},{low_level_con}"
            csc_path.append(condition)

    csc_path_with_loop_count = []
    condition_count_map: dict = {}
    for condition in csc_path:
        only_condition = condition.split(",")[0]
        if only_condition not in condition_count_map:
            condition_count_map[only_condition] = 1
            csc_path_with_loop_count.append(f"{condition},1")
        else:
            condition_count_map[only_condition] = condition_count_map[only_condition] + 1
            csc_path_with_loop_count.append(f"{condition},{condition_count_map[only_condition]}")
    return csc_path_with_loop_count
