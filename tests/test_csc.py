"""
CSC Engine Test Suite — ported from csc_expanded.py.

Tests the core CCT data structure, CSC algorithms, expansion features,
and integration with real Java execution traces.
"""

import os
import sys
import tempfile
import subprocess
import pickle

# Add parent dir to path so we can import csc_engine
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from csc_engine import (
    CCT, Condition, ConditionResult, Result, INFEASIBLE_MARKER,
    CCT_NOT_INITIALIZED, parse_path_info,
    execution_path_2_csc_path, solver_check_z3, java_expr_to_z3,
    add_value_constraints,
)


def _make_condition(cond_str, input_constraint="", loop_count=1):
    return Condition(line_number=1, condition_string=cond_str,
                     input_constraint=input_constraint if input_constraint else cond_str,
                     loop_count=loop_count)


def _make_cr(cond_str, result, constraint="", loop_count=1):
    return ConditionResult(
        condition=_make_condition(cond_str, constraint, loop_count),
        result=result)


# ===========================================================================
# Test 1: Basic CCT Construction
# ===========================================================================

def test_basic_cct_construction():
    cct = CCT()
    path1 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", True, "!(n <= 1) && (n/2 > 1)"),
    ]
    cct.add_sequence(path1, "tc_0")
    path2 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", False, "!(n <= 1) && !(n/2 > 1)"),
    ]
    cct.add_sequence(path2, "tc_1")
    assert cct.root is not None
    assert cct.root.left is not None
    inner = cct.root.left
    assert not inner.is_leaf
    assert inner.left is not None
    assert inner.right is not None


# ===========================================================================
# Test 2: Ancestor Check
# ===========================================================================

def test_ancestor_check_simple():
    cct = CCT()
    path1 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", True, "!(n <= 1) && (n/2 > 1)"),
    ]
    cct.add_sequence(path1, "tc_0")
    path_to_node = [_make_cr("n <= 1", False, "!(n <= 1)")]
    result = cct._has_ancestor_with_same_condition(path_to_node, "i > 1", is_right_branch=True)
    assert not result, "Should NOT find matching ancestor"

    path2 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", True, "!(n <= 1) && (n/2 > 1)"),
        _make_cr("n % i == 0", True, "!(n <= 1) && (n/2 > 1) && (n/2 | n)"),
        _make_cr("i > 1", True, "...", loop_count=2),
    ]
    cct.add_sequence(path2, "tc_2")
    path_to_deep = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", True, "!(n <= 1) && (n/2 > 1)"),
        _make_cr("n % i == 0", True, "!(n <= 1) && (n/2 > 1) && (n/2 | n)"),
    ]
    result = cct._has_ancestor_with_same_condition(path_to_deep, "i > 1", is_right_branch=True)
    assert result, "Should find matching ancestor"


# ===========================================================================
# Test 3: check_for_csc — No Ancestor
# ===========================================================================

def test_check_for_csc_no_ancestor():
    cct = CCT()
    path1 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", True, "i > 1"),
    ]
    cct.add_sequence(path1, "tc_0")
    result = cct.check_for_csc()
    assert result is not None, "Should find uncovered branch"
    assert len(result) == 2
    assert result[-1].condition.condition_string == "i > 1"
    assert result[-1].result == False


# ===========================================================================
# Test 4: check_for_csc — Ancestor Match (Original CSC)
# ===========================================================================

def test_check_for_csc_with_ancestor_original():
    cct = CCT(use_bounded_range=False)
    path1 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", True, "i > 1"),
        _make_cr("n % i == 0", False, "!(n % i == 0)"),
        _make_cr("i > 1", True, "...", loop_count=2),
    ]
    cct.add_sequence(path1, "tc_0")
    result = cct.check_for_csc()
    assert result is not None, "Should find uncovered branch"
    assert result[-1].condition.condition_string == "i > 1"
    assert result[-1].result == False

    path2 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", False, "!(i > 1)"),
    ]
    cct.add_sequence(path2, "tc_2")
    result = cct.check_for_csc()
    assert result is not None
    assert result[-1].condition.condition_string == "n % i == 0"
    assert result[-1].result == True

    path3 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", True, "i > 1"),
        _make_cr("n % i == 0", True, "n % i == 0"),
    ]
    cct.add_sequence(path3, "tc_3")
    result = cct.check_for_csc()
    assert result is not None
    assert result[-1].condition.condition_string == "n <= 1"
    assert result[-1].result == True

    path4 = [_make_cr("n <= 1", True, "n <= 1")]
    cct.add_sequence(path4, "tc_4")
    result = cct.check_for_csc()
    assert result is None, "CCT should be FULL"


# ===========================================================================
# Test 5: Truncated Leaf Detection
# ===========================================================================

def test_truncated_leaf_detection():
    cct = CCT()
    path1 = [
        _make_cr("x >= 0", True, "x >= 0"),
        _make_cr("x > 10", True, "x > 10"),
        _make_cr("x >= 0", True, "...", loop_count=2),
        _make_cr("x > 10", True, "...", loop_count=2),
        _make_cr("x >= 0", True, "...", loop_count=3),
    ]
    cct.add_sequence(path1, "tc_0")
    root = cct.root
    assert root is not None
    inner3 = root.right.right.right
    truncated_leaf = inner3.right
    assert cct._is_truncated_leaf(truncated_leaf)
    assert not cct._is_infeasible_leaf(truncated_leaf)
    assert truncated_leaf.truncated_remainder is not None
    assert len(truncated_leaf.truncated_remainder) == 1


# ===========================================================================
# Test 6: Truncated Leaf Promotion
# ===========================================================================

def test_truncated_leaf_promotion():
    cct = CCT()
    path1 = [
        _make_cr("x >= 0", True, "x >= 0"),
        _make_cr("x > 10", True, "x > 10"),
        _make_cr("x >= 0", True, "...", loop_count=2),
        _make_cr("x > 10", True, "...", loop_count=2),
        _make_cr("x >= 0", True, "...", loop_count=3),
    ]
    cct.add_sequence(path1, "tc_0")
    root = cct.root
    inner3 = root.right.right.right
    truncated_leaf = inner3.right
    assert cct._is_truncated_leaf(truncated_leaf)
    cct._promote_truncated_leaf(inner3, is_right_child=True)
    new_internal = inner3.right
    assert not new_internal.is_leaf
    assert new_internal.is_expanded
    assert new_internal.condition.condition_string == "x >= 0"
    assert new_internal.condition.loop_count == 3
    assert new_internal.right is not None
    assert new_internal.right.is_leaf
    assert "tc_0" in (new_internal.right.test_cases or set())
    assert new_internal.left is None


# ===========================================================================
# Test 7: Backward Compat Pickle
# ===========================================================================

def test_backward_compat_pickle():
    cct1 = CCT(use_bounded_range=True, range_bound=100)
    path1 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", True, "i > 1"),
    ]
    cct1.add_sequence(path1, "tc_0")

    with tempfile.NamedTemporaryFile(suffix=".pkl", delete=False) as f:
        tmpfile = f.name
    try:
        cct1.save_to_file(tmpfile)
        assert hasattr(cct1.root, 'is_expanded')
        assert hasattr(cct1.root, 'truncated_remainder')

        # Strip new fields to simulate old pickle
        def strip_new_fields(node):
            if node is None:
                return
            if hasattr(node, 'is_expanded'):
                delattr(node, 'is_expanded')
            if hasattr(node, 'truncated_remainder'):
                delattr(node, 'truncated_remainder')
            strip_new_fields(node.left)
            strip_new_fields(node.right)

        strip_new_fields(cct1.root)
        with open(tmpfile, 'wb') as f:
            pickle.dump(cct1.root, f)

        cct2 = CCT.load_from_file(tmpfile)
        assert cct2 is not None

        def check_fields(node):
            if node is None:
                return
            assert hasattr(node, 'is_expanded')
            assert node.is_expanded == False
            assert hasattr(node, 'truncated_remainder')
            assert node.truncated_remainder is None
            check_fields(node.left)
            check_fields(node.right)

        check_fields(cct2.root)
    finally:
        os.unlink(tmpfile)


# ===========================================================================
# Test 8: DOT Output
# ===========================================================================

def test_dot_output():
    cct = CCT(use_bounded_range=True, range_bound=200)
    path1 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", True, "i > 1"),
        _make_cr("n % i == 0", True, "n % i == 0"),
    ]
    cct.add_sequence(path1, "tc_0")
    path2 = [
        _make_cr("n <= 1", True, "n <= 1"),
    ]
    cct.add_sequence(path2, "tc_1")
    cct.mark_infeasible([
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", False, "!(i > 1)"),
    ])

    dot = cct.to_dot()
    assert "digraph CCT" in dot
    assert "node0" in dot
    assert "INFEASIBLE" in dot or "✗" in dot

    with tempfile.NamedTemporaryFile(suffix=".dot", delete=False) as f:
        tmpfile = f.name
    try:
        cct.save_dot(tmpfile)
        assert os.path.exists(tmpfile)
        with open(tmpfile) as f:
            content = f.read()
        assert "digraph CCT" in content
    finally:
        os.unlink(tmpfile)
        png = tmpfile.replace('.dot', '.png')
        if os.path.exists(png):
            os.unlink(png)


# ===========================================================================
# Test 9: Save/Load Roundtrip
# ===========================================================================

def test_save_load_roundtrip():
    cct1 = CCT(use_bounded_range=True, range_bound=150)
    path1 = [
        _make_cr("a > 0", True, "a > 0"),
        _make_cr("b < 10", False, "a > 0 && !(b < 10)"),
    ]
    cct1.add_sequence(path1, "tc_0")

    with tempfile.NamedTemporaryFile(suffix=".pkl", delete=False) as f:
        tmpfile = f.name
    try:
        cct1.save_to_file(tmpfile)
        cct2 = CCT.load_from_file(tmpfile)
        assert cct2 is not None
        assert cct2.root is not None
        assert not cct2.root.is_leaf
        assert cct2.root.condition.condition_string == "a > 0"
        result = cct2.check_for_csc()
        assert result is not None
    finally:
        os.unlink(tmpfile)


# ===========================================================================
# Test 10: Z3 Helper Integration
# ===========================================================================

def test_z3_helpers():
    var_types = {"x": "int", "y": "int", "return_value": "int"}
    expr = "x > 5 && y < 10"
    z3_expr = java_expr_to_z3(expr, var_types)
    assert z3_expr is not None
    result = solver_check_z3(z3_expr, var_types)
    assert result != "OK"
    assert "x=" in result
    assert "y=" in result


# ===========================================================================
# Test 11: Parse Path Info
# ===========================================================================

def test_parse_path_info():
    csc_path = [
        "n <= 1,False,!(n <= 1),1",
        "i > 1,True,!(n <= 1) && (n/2 > 1),1",
        "n % i == 0,True,!(n <= 1) && (n/2 > 1) && (n/2 | n),1",
    ]
    results = parse_path_info(csc_path)
    assert len(results) == 3
    assert results[0].condition.condition_string == "n <= 1"
    assert results[0].result == False
    assert results[0].condition.loop_count == 1
    assert results[1].condition.condition_string == "i > 1"
    assert results[1].result == True


# ===========================================================================
# Test 12: Parse Execution Path
# ===========================================================================

def test_parse_execution_path():
    from csc_engine import parse_execution_path, contains_condition_expr

    trace = """
Function input int parameter n = 10
Evaluating if condition: n <= 1 is evaluated as: false
i = 9, current value of i: 9
Entering loop with condition: i > 1 is evaluated as: true
Exiting loop, condition no longer holds: i > 1 is evaluated as: false
some other noise line
REP
NP detecting: x = true
PARAM_MAP: callerVar -> calleeParam, current value of callerVar: 5
RETURN_VALUE: foo() = 42, current value of return_value : 42
""".strip()

    path = parse_execution_path(trace)
    assert len(path) >= 7, f"Expected >=7 lines, got {len(path)}"
    assert any("Function input" in p for p in path)
    assert any("Evaluating if condition" in p for p in path)
    assert any("Entering loop" in p for p in path)
    assert any("Exiting loop" in p for p in path)
    assert any("REP" in p for p in path)
    assert any("NP detecting" in p for p in path)
    assert any("PARAM_MAP:" in p for p in path)
    assert any("RETURN_VALUE:" in p for p in path)

    # contains_condition_expr
    assert contains_condition_expr("Evaluating if condition: x > 5 is evaluated as: true")
    assert contains_condition_expr("Entering loop with condition: i > 1 is evaluated as: true")
    assert contains_condition_expr("Exiting loop, condition no longer holds: i > 1 is evaluated as: false")
    assert contains_condition_expr("Entering forloop with condition: j < 10 is evaluated as: true")
    assert contains_condition_expr("Exiting forloop, condition no longer holds: j < 10 is evaluated as: false")
    assert not contains_condition_expr("x = 5, current value of x: 5")


# ===========================================================================
# Test 13: trans_2_csc_condition All Patterns
# ===========================================================================

def test_trans_2_csc_condition():
    from csc_engine import trans_2_csc_condition

    r1 = trans_2_csc_condition("Evaluating if condition: n <= 1 is evaluated as: false")
    assert r1 == "n <= 1,False", f"Got: {r1}"

    r2 = trans_2_csc_condition("Evaluating if condition: x > 5 is evaluated as: true")
    assert r2 == "x > 5,True", f"Got: {r2}"

    r3 = trans_2_csc_condition("Entering loop with condition: i > 1 is evaluated as: true")
    assert r3 == "i > 1,True", f"Got: {r3}"

    r4 = trans_2_csc_condition("Exiting loop, condition no longer holds: i > 1 is evaluated as: false")
    assert r4 == "i > 1,False", f"Got: {r4}"

    r5 = trans_2_csc_condition("Entering forloop with condition: j < 10 is evaluated as: true")
    assert r5 == "j < 10,True", f"Got: {r5}"

    r6 = trans_2_csc_condition("Exiting forloop, condition no longer holds: j < 10 is evaluated as: false")
    assert r6 == "j < 10,False", f"Got: {r6}"


# ===========================================================================
# Test 14: update_D_with_execution_path
# ===========================================================================

def test_update_D_with_execution_path():
    from csc_engine import update_D_with_execution_path

    # Simple variable substitution
    exec_path = [
        "x = 5, current value of x: 5",
        "y = 10, current value of y: 10",
    ]
    D = "x > 0 && y < 20"
    result = update_D_with_execution_path(D, exec_path, ["x", "y"])
    assert "5 > 0 && 10 < 20" in result or "5 > 0" in result, f"Got: {result}"

    # NP detecting substitution
    exec_path_np = [
        "NP detecting: isSafe = true",
    ]
    D2 = "isSafe && x > 0"
    result2 = update_D_with_execution_path(D2, exec_path_np, ["x"])
    assert "true &&" in result2 or "true" in result2, f"Got: {result2}"

    # __var__ normalization
    exec_path_norm = []
    D3 = "__x__ > 0"
    result3 = update_D_with_execution_path(D3, exec_path_norm, ["x"])
    assert "__x__" not in result3, f"Got: {result3}"
    assert "x > 0" in result3, f"Got: {result3}"


# ===========================================================================
# Test 15: execution_path_2_csc_path
# ===========================================================================

def test_execution_path_2_csc_path():
    from csc_engine import execution_path_2_csc_path

    exec_path = [
        "Function input int parameter n = 10",
        "Evaluating if condition: n <= 1 is evaluated as: false",
        "i = n - 1, current value of i: n - 1",
        "Entering loop with condition: i > 1 is evaluated as: true",
        "Evaluating if condition: n % i == 0 is evaluated as: true",
    ]

    csc_path = execution_path_2_csc_path(exec_path, ["n"])
    assert len(csc_path) == 3, f"Expected 3 conditions, got {len(csc_path)}: {csc_path}"

    # First condition: n <= 1, False
    assert csc_path[0].startswith("n <= 1,False,"), f"Got: {csc_path[0]}"
    # Second: i > 1, True (loop entry)
    assert "i > 1,True" in csc_path[1], f"Got: {csc_path[1]}"
    # Third: n % i == 0, True
    assert "n % i == 0,True" in csc_path[2], f"Got: {csc_path[2]}"

    # Each element has 4 comma-separated parts + loop count appended
    for item in csc_path:
        parts = item.split(",")
        assert len(parts) >= 4, f"Expected >=4 parts in '{item}', got {len(parts)}"


# ===========================================================================
# Test 16: get_ct_from_execution_path
# ===========================================================================

def test_get_ct_from_execution_path():
    from csc_engine import get_ct_from_execution_path

    exec_path = [
        "Function input int parameter n = 10",
        "Evaluating if condition: n <= 1 is evaluated as: false",
        "i = n - 1, current value of i: n - 1",
        "Entering loop with condition: i > 1 is evaluated as: true",
        "Evaluating if condition: n % i == 0 is evaluated as: false",
    ]

    ct = get_ct_from_execution_path(exec_path)
    assert "n <= 1" in ct or "!(n <= 1)" in ct or ct != "", f"Got empty or unexpected: '{ct}'"
    # Should contain the conditions (order depends on reverse walk + substitution)
    assert len(ct) > 0, "Path constraint should not be empty"


# ===========================================================================
# Test 17: exist_flag_in_path
# ===========================================================================

def test_exist_flag_in_path():
    from csc_engine import exist_flag_in_path

    assert exist_flag_in_path(["REP", "other line"])
    assert exist_flag_in_path(["line1", "REP is here"])
    assert not exist_flag_in_path(["line1", "line2", "no flag here"])


# ===========================================================================
# Test 18: parse_class_name
# ===========================================================================

def test_parse_class_name():
    from csc_engine import parse_class_name

    assert parse_class_name("public class Foo { }") == "Foo"
    assert parse_class_name("class Bar { }") == "Bar"
    assert parse_class_name("private static class Inner { }") == "Inner"
    assert parse_class_name("public final class Constants { }") == "Constants"
    assert parse_class_name("no class here") == "classNameUnknown"


# ===========================================================================
# Test 19: add_value_constraints
# ===========================================================================

def test_add_value_constraints():
    from csc_engine import add_value_constraints, add_bounded_range_constraints

    var_types = {"x": "int", "y": "int"}
    result = add_value_constraints("x > 5", var_types)
    assert "x > 5" in result
    assert "x >=" in result or "x <=" in result or "x >" in result
    assert "y" in result

    bounded = add_bounded_range_constraints("x > 5", var_types, bound=200)
    assert "x > 5" in bounded
    assert "200" in bounded or "-200" in bounded


# ===========================================================================
# Test 20: run_java_code (now that fix #1 is in place)
# ===========================================================================

def test_run_java_code():
    from csc_engine.java_exec import run_java_code

    code = 'public class TestRun { public static void main(String[] args) { System.out.println("RUN_OK"); } }'
    result = run_java_code(code)
    assert result != "", "run_java_code should not return empty string"
    assert result.returncode == 0, f"Expected returncode 0, got {result.returncode}"
    assert "RUN_OK" in result.stdout, f"Expected RUN_OK in stdout, got: {result.stdout!r}"


# ===========================================================================
# Test 21: Expanded CSC — bounded range satisfiability
# ===========================================================================

def test_expanded_csc_bounded_range():
    cct = CCT(use_bounded_range=True, range_bound=200)

    # Build a CCT with an ancestor match situation
    path1 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", True, "i > 1"),
        _make_cr("n % i == 0", False, "!(n % i == 0)"),
        _make_cr("i > 1", True, "i > 1", loop_count=2),
    ]
    cct.add_sequence(path1, "tc_0")

    var_types = {"n": "int", "i": "int", "return_value": "int"}

    # The T branch of i>1 (cnt=1) is covered, F branch is None
    # There's an ancestor match: root's "i>1" (cnt=1) vs deep "i>1" (cnt=2)
    # With expanded mode, it should check bounded range before skipping
    seq = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
    ]
    # i>1, False branch — ancestor match with self
    sat = cct._is_bounded_range_satisfiable(
        seq + [_make_cr("i > 1", False, "!(n <= 1) && !(i > 1)")], var_types)
    assert isinstance(sat, bool)

    global_sat = cct._is_globally_satisfiable(
        seq + [_make_cr("i > 1", False, "!(n <= 1) && !(i > 1)")], var_types)
    assert isinstance(global_sat, bool)


# ===========================================================================
# Test 22: discover_all_uncovered
# ===========================================================================

def test_discover_all_uncovered():
    cct = CCT()
    path1 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", True, "i > 1"),
    ]
    cct.add_sequence(path1, "tc_0")

    var_types = {"n": "int", "i": "int", "return_value": "int"}
    branches = cct.discover_all_uncovered(var_types)
    assert isinstance(branches, list)
    # Should find at least the F branch of i>1 and the T branch of n<=1
    assert len(branches) >= 1, f"Expected >=1 uncovered branches, got {len(branches)}"


# ===========================================================================
# Test 23: check_for_csc with var_types (expanded mode)
# ===========================================================================

def test_csc_with_var_types():
    cct = CCT(use_bounded_range=True, range_bound=200)
    path1 = [
        _make_cr("n <= 1", False, "!(n <= 1)"),
        _make_cr("i > 1", True, "i > 1"),
    ]
    cct.add_sequence(path1, "tc_0")

    var_types = {"n": "int", "i": "int", "return_value": "int"}
    result = cct.check_for_csc(var_types)
    # Should find an uncovered branch (either i>1 F or n<=1 T)
    assert result is not None, "Should find uncovered branch in expanded mode"
    assert len(result) >= 1


# ===========================================================================
# Test 24: generate_tcs_by_csc — initial call (CCT not initialized)
# ===========================================================================

def test_generate_tcs_by_csc_initial():
    from csc_engine import generate_tcs_by_csc, CCT_NOT_INITIALIZED

    code = """public class TestCSC {
    public static int foo(int n) {
        System.out.println("Function input int parameter n = " + n);
        System.out.println("Evaluating if condition: n <= 1 is evaluated as: " + (n <= 1));
        if (n <= 1) { return -1; }
        return 1;
    }
    public static void main(String[] args) {
        int r = foo(5);
        System.out.println("RETURN_VALUE: foo() = " + r);
    }
}"""
    result = generate_tcs_by_csc(code, session_id="test_csc_init")
    assert result.status == CCT_NOT_INITIALIZED, \
        f"Expected status {CCT_NOT_INITIALIZED} (CCT_NOT_INITIALIZED), got {result.status}"


# ===========================================================================
# Main test runner
# ===========================================================================

if __name__ == "__main__":
    tests = [
        ("Basic CCT Construction", test_basic_cct_construction),
        ("Ancestor Check Simple", test_ancestor_check_simple),
        ("check_for_csc No Ancestor", test_check_for_csc_no_ancestor),
        ("check_for_csc With Ancestor (Original)", test_check_for_csc_with_ancestor_original),
        ("Truncated Leaf Detection", test_truncated_leaf_detection),
        ("Truncated Leaf Promotion", test_truncated_leaf_promotion),
        ("Backward Compat Pickle", test_backward_compat_pickle),
        ("DOT Output", test_dot_output),
        ("Save/Load Roundtrip", test_save_load_roundtrip),
        ("Z3 Helper Integration", test_z3_helpers),
        ("Parse Path Info", test_parse_path_info),
        ("Parse Execution Path", test_parse_execution_path),
        ("trans_2_csc_condition", test_trans_2_csc_condition),
        ("update_D_with_execution_path", test_update_D_with_execution_path),
        ("execution_path_2_csc_path", test_execution_path_2_csc_path),
        ("get_ct_from_execution_path", test_get_ct_from_execution_path),
        ("exist_flag_in_path", test_exist_flag_in_path),
        ("parse_class_name", test_parse_class_name),
        ("add_value_constraints", test_add_value_constraints),
        ("run_java_code", test_run_java_code),
        ("Expanded CSC Bounded Range", test_expanded_csc_bounded_range),
        ("discover_all_uncovered", test_discover_all_uncovered),
        ("check_for_csc with var_types", test_csc_with_var_types),
        ("generate_tcs_by_csc Initial", test_generate_tcs_by_csc_initial),
    ]

    passed = 0
    failed = 0

    for name, test_fn in tests:
        try:
            test_fn()
            passed += 1
            print(f"  PASS {name}")
        except Exception as e:
            failed += 1
            print(f"  FAIL {name}: {e}")
            import traceback
            traceback.print_exc()

    print(f"\n{'=' * 60}")
    print(f"Results: {passed} passed, {failed} failed out of {len(tests)} tests")
    if failed == 0:
        print("All tests passed!")
    sys.exit(0 if failed == 0 else 1)
