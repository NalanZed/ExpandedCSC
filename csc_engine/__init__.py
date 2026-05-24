"""
CSC Engine — Condition Sequence Coverage Test Case Generation.

A Python-first library for systematically exploring program paths using a
Condition Case Tree (CCT). Uses Z3 constraint solving to generate test inputs
for uncovered branches.

Quick start::

    from csc_engine import CCT, generate_tcs_by_csc, batch_discover, batch_verify_and_merge

    # Create a CCT and add an execution path
    cct = CCT(use_bounded_range=True, range_bound=200)
    cct.add_sequence(condition_results, "tc_0")

    # Find the next uncovered branch
    target = cct.check_for_csc(var_types)
    if target:
        path_constraint = cct.construct_path_constraint(target)
        # ... Z3-solve for inputs, execute program, add new path ...

    # Visualize
    cct.save_dot("cct.dot")  # renders to cct.png if Graphviz is installed

    # Or use high-level orchestration
    result = generate_tcs_by_csc(java_program, session_id="my_run")
"""

from .cct import (
    CCT,
    Node,
    Condition,
    ConditionResult,
    Result,
    INFEASIBLE_MARKER,
    RANGE_EXCLUDED_MARKER,
    CCT_NOT_INITIALIZED,
    MAX_LOOP_BOUND,
    parse_path_info,
)

from .csc import (
    generate_tcs_by_csc,
    batch_discover,
    batch_verify_and_merge,
    parse_execution_path,
    exist_flag_in_path,
    get_ct_from_execution_path,
)

from .z3_helpers import (
    java_expr_to_z3,
    solver_check_z3,
    parse_result,
    add_value_constraints,
    add_bounded_range_constraints,
)

from .execution_path import (
    execution_path_2_csc_path,
    update_D_with_execution_path,
    trans_2_csc_condition,
    contains_condition_expr,
)

from .java_exec import (
    run_java_code,
    get_class_name,
    parse_top_level_md_def,
    parse_class_name,
)

from .logging_setup import (
    setup_logging,
    add_file_handler,
)

__all__ = [
    # Core CCT
    "CCT", "Node", "Condition", "ConditionResult", "Result",
    "INFEASIBLE_MARKER", "RANGE_EXCLUDED_MARKER",
    "CCT_NOT_INITIALIZED", "MAX_LOOP_BOUND",
    "parse_path_info",
    # CSC orchestration
    "generate_tcs_by_csc", "batch_discover", "batch_verify_and_merge",
    "parse_execution_path", "exist_flag_in_path", "get_ct_from_execution_path",
    # Z3 helpers
    "java_expr_to_z3", "solver_check_z3", "parse_result",
    "add_value_constraints", "add_bounded_range_constraints",
    # Execution path
    "execution_path_2_csc_path", "update_D_with_execution_path",
    "trans_2_csc_condition", "contains_condition_expr",
    # Java execution
    "run_java_code", "get_class_name", "parse_top_level_md_def",
    "parse_class_name",
    # Logging
    "setup_logging", "add_file_handler",
]
