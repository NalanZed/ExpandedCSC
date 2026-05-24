#!/usr/bin/env python3
"""
CSC Test Case Generator — all-in-one CLI tool.

Usage:
    python3 csc_tool.py <path/to/MyClass.java> [options]

Options:
    --mode MODE         original | expanded (default: expanded)
    --range-bound N     Bounded range for expanded mode (default: 200)
    --bootstrap VAL     Bootstrap input value — "var1=5,var2=10" (default: first int param=5)
    --max-iter N        Max CSC iterations (default: 30)
    --no-auto-instrument  Skip auto-instrumentation (Java file is already instrumented)
    --session NAME      Session ID for CCT persistence (default: auto-generated from classname)
    --output FILE       Write generated test cases as JSON to FILE
    --keep-artifacts    Don't clean up temp files
    --debug, -v         Enable verbose debug output (logs to file + console)
    -h, --help          Show this help

Examples:
    # Auto-instrument + full CSC loop
    python3 csc_tool.py dataset/CSC_V2_dataset/Try1.java

    # Already-instrumented file + original CSC mode
    python3 csc_tool.py my_instrumented.java --no-auto-instrument --mode original

    # With bootstrap x=42, max 50 iterations
    python3 csc_tool.py MyClass.java --bootstrap "x=42" --max-iter 50
"""

import sys
import os
import re
import json
import logging
import subprocess
import shutil
import tempfile
import argparse
from pathlib import Path

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from csc_engine import (
    CCT, CCT_NOT_INITIALIZED,
    parse_execution_path, execution_path_2_csc_path, parse_path_info,
    parse_result, add_value_constraints,
)
from csc_engine.java_exec import parse_top_level_md_def, parse_class_name
from csc_engine.csc import _save_cct
from csc_engine.logging_setup import setup_logging, add_file_handler

logger = logging.getLogger("csc_tool")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

BRIDGE_JAR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "java_bridge", "target",
                           "csc-bridge-0.1.0-jar-with-dependencies.jar")
RUNNABLE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "dataset", "runnable")


def find_bridge_jar():
    """Locate the bridge JAR — built JAR first, then check for any in target/."""
    if os.path.exists(BRIDGE_JAR):
        return BRIDGE_JAR
    # Try glob for any matching jar
    target_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "java_bridge", "target")
    if os.path.isdir(target_dir):
        jars = list(Path(target_dir).glob("*-with-dependencies.jar"))
        if jars:
            return str(jars[0])
    return None


def auto_instrument(java_file: str) -> str:
    """Run the java_bridge JAR to instrument a Java file. Returns path to instrumented file."""
    jar = find_bridge_jar()
    if jar is None:
        logger.error("java_bridge JAR not found. Build it first:")
        logger.error("  cd java_bridge && mvn clean package")
        logger.error("Or use --no-auto-instrument if your file is already instrumented.")
        sys.exit(1)

    out_file = java_file.replace(".java", "_instrumented.java")
    result = subprocess.run(
        ["java", "-jar", jar, java_file, out_file],
        capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        logger.error(f"Instrumentation failed: {result.stderr}")
        sys.exit(1)
    logger.info(f"  [instrument] {java_file} -> {out_file}")
    return out_file


def compile_java(java_file: str) -> str:
    """Compile a Java file. Returns the class name."""
    classname = parse_class_name(open(java_file).read())
    os.makedirs(RUNNABLE_DIR, exist_ok=True)

    # Copy to runnable dir
    dest = os.path.join(RUNNABLE_DIR, f"{classname}.java")
    shutil.copy(java_file, dest)

    result = subprocess.run(
        ["javac", dest],
        capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        logger.error(f"Compilation failed:\n{result.stderr}")
        sys.exit(1)
    logger.info(f"  [compile] {classname}.class")
    return classname


def execute_java(classname: str, inputs: dict) -> str:
    """Run a compiled Java class with given inputs. Returns stdout."""
    # Build argument list from inputs dict (in order)
    args = [str(v) for v in inputs.values()]
    result = subprocess.run(
        ["java", "-cp", RUNNABLE_DIR, classname] + args,
        capture_output=True, text=True, timeout=30)
    if result.returncode != 0 and "Exception" in (result.stderr or ""):
        logger.warning(f"  [execute] WARNING: {result.stderr[:200]}")
    return result.stdout or ""


def build_main_method(java_code: str, classname: str, inputs: dict) -> str:
    """Generate a main method that calls the target function with specific inputs."""
    var_types = parse_top_level_md_def(java_code)
    # Find the target method name
    func_name = None
    for var, vtype in var_types.items():
        if var != "return_value":
            # Look for the method containing this parameter
            for line in java_code.splitlines():
                m = re.search(rf'(?:public|private|protected)\s+static\s+\w+\s+(\w+)\s*\([^)]*{var}[^)]*\)', line)
                if m:
                    func_name = m.group(1)
                    break
            if func_name:
                break

    if func_name is None:
        # Fallback: find first static non-main method
        for line in java_code.splitlines():
            m = re.search(r'static\s+\w+\s+(\w+)\s*\(', line)
            if m and m.group(1) != 'main':
                func_name = m.group(1)
                break

    if func_name is None:
        func_name = "unknown"

    args_str = ", ".join(str(v) for v in inputs.values())

    main = f'''
    public static void main(String[] args) {{
        java.util.Map<String, String> inputs = new java.util.HashMap<>();
        '''

    for var, val in inputs.items():
        vtype = var_types.get(var, "int")
        if vtype in ("int", "char"):
            main += f'        int {var} = {val};\n'
        elif vtype in ("float", "double"):
            main += f'        double {var} = {val};\n'
        elif vtype in ("boolean", "bool"):
            main += f'        boolean {var} = {str(val).lower()};\n'
        else:
            main += f'        int {var} = {val};\n'

    main += f'''
        {var_types.get("return_value", "int")} r = {func_name}({args_str});
        System.out.println("RETURN_VALUE: {func_name}() = " + r);
    }}
    '''
    return main


def insert_main_method(java_code: str, main_method: str) -> str:
    """Insert a main method into a Java class before its closing brace."""
    lines = java_code.split('\n')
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


def build_default_inputs(var_types: dict) -> dict:
    """Build a default input dict from var types (int=5, char='a', etc.)."""
    defaults = {}
    for var, vtype in var_types.items():
        if var == "return_value":
            continue
        if vtype in ("int", "char"):
            defaults[var] = 5
        elif vtype in ("float", "double"):
            defaults[var] = 1.0
        elif vtype in ("boolean", "bool"):
            defaults[var] = True
        else:
            defaults[var] = 5
    return defaults


def parse_bootstrap_arg(arg_str: str) -> dict:
    """Parse 'var1=5,var2=10' into a dict."""
    result = {}
    for part in arg_str.split(","):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            k = k.strip()
            v = v.strip()
            # Try int, then float, then bool, then string
            try:
                result[k] = int(v)
            except ValueError:
                try:
                    result[k] = float(v)
                except ValueError:
                    if v.lower() in ("true", "false"):
                        result[k] = v.lower() == "true"
                    else:
                        result[k] = v
    return result


def main():
    parser = argparse.ArgumentParser(
        description="CSC Test Case Generator — all-in-one CLI",
        add_help=False)
    parser.add_argument("java_file", help="Path to the Java source file")
    parser.add_argument("--mode", choices=["original", "expanded"],
                        default="expanded", help="CSC mode (default: expanded)")
    parser.add_argument("--range-bound", type=int, default=200,
                        help="Bounded range for expanded mode (default: 200)")
    parser.add_argument("--bootstrap", type=str, default=None,
                        help='Bootstrap inputs, e.g. "x=5,y=10"')
    parser.add_argument("--max-iter", type=int, default=30,
                        help="Max CSC iterations (default: 30)")
    parser.add_argument("--no-auto-instrument", action="store_true",
                        help="Skip instrumentation (file already instrumented)")
    parser.add_argument("--session", type=str, default=None,
                        help="Session ID (default: derived from classname)")
    parser.add_argument("--output", type=str, default=None,
                        help="Write generated test cases as JSON to FILE")
    parser.add_argument("--keep-artifacts", action="store_true",
                        help="Don't clean up temp files")
    parser.add_argument("--debug", "-v", action="store_true",
                        help="Enable verbose debug output")
    parser.add_argument("-h", "--help", action="store_true",
                        help="Show help message")

    args = parser.parse_args()

    if args.help:
        print(__doc__)
        sys.exit(0)

    java_file = args.java_file
    if not os.path.exists(java_file):
        logger.error(f"File not found: {java_file}")
        sys.exit(1)

    use_expanded = args.mode == "expanded"
    range_bound = args.range_bound
    max_iter = args.max_iter
    session_id = args.session or os.path.splitext(os.path.basename(java_file))[0].lower()

    # Initialize logging (console only; file handler attached after classname is known)
    setup_logging(debug=args.debug)

    logger.info("=" * 55)
    logger.info("  CSC Engine — Test Case Generator")
    logger.info("=" * 55)
    logger.info(f"  Source:       {java_file}")
    logger.info(f"  Mode:         {'Expanded CSC' if use_expanded else 'Original CSC'}")
    if use_expanded:
        logger.info(f"  Range bound:  +/- {range_bound}")
    logger.info(f"  Max iter:     {max_iter}")
    logger.info(f"  Session:      {session_id}")
    logger.info("")

    # -------------------------------------------------------------------
    # Step 1: Instrument (or skip)
    # -------------------------------------------------------------------
    if args.no_auto_instrument:
        instrumented_file = java_file
        logger.info("[1/3] Skipping instrumentation (--no-auto-instrument)")
    else:
        logger.info("[1/3] Auto-instrumenting Java source...")
        instrumented_file = auto_instrument(java_file)

    # Read the instrumented source
    java_code = open(instrumented_file).read()
    classname = parse_class_name(java_code)
    var_types = parse_top_level_md_def(java_code)
    input_vars = [v for v in var_types if v != "return_value"]

    # Attach file handler now that we know session_id and classname
    add_file_handler(session_id, classname)

    logger.info(f"  Class:        {classname}")
    logger.info(f"  Params:       {var_types}")
    logger.info("")

    # -------------------------------------------------------------------
    # Step 2: Compile
    # -------------------------------------------------------------------
    logger.info("[2/3] Compiling...")
    compile_java(instrumented_file)

    # -------------------------------------------------------------------
    # Step 3: CSC Loop
    # -------------------------------------------------------------------
    logger.info("[3/3] CSC Loop")
    logger.info("-" * 45)

    # Determine bootstrap inputs
    if args.bootstrap:
        bootstrap_inputs = parse_bootstrap_arg(args.bootstrap)
    else:
        bootstrap_inputs = build_default_inputs(var_types)

    generated_test_cases = []  # list of {iteration, inputs, path_constraint, status}
    cct_pkl = f"csc_tmp/{session_id}/{classname}/{classname}_cct.pkl"

    for iteration in range(1, max_iter + 1):
        # Load CCT
        if os.path.exists(cct_pkl):
            cct = CCT.load_from_file(cct_pkl)
            if cct is not None and args.debug:
                cct._debug = True
                logging.getLogger("csc_engine.cct").setLevel(logging.DEBUG)
        else:
            cct = CCT(use_bounded_range=use_expanded, range_bound=range_bound,
                      debug=args.debug)

        if cct is None:
            cct = CCT(use_bounded_range=use_expanded, range_bound=range_bound,
                      debug=args.debug)

        cct.print_tree()

        # Find uncovered branch
        target = cct.check_for_csc(var_types if use_expanded else None)

        if target is None:
            if cct.root is None:
                # Need bootstrap
                logger.info(f"\n  [Iter {iteration}] CCT not initialized — running bootstrap")
                logger.info(f"  Bootstrap inputs: {bootstrap_inputs}")

                # Build runnable with main method
                main_md = build_main_method(java_code, classname, bootstrap_inputs)
                runnable_code = insert_main_method(java_code, main_md)

                # Write, compile, and execute
                thread_dir = f"{RUNNABLE_DIR}/{session_id}/bootstrap"
                os.makedirs(thread_dir, exist_ok=True)
                tmp_java = f"{thread_dir}/{classname}.java"
                with open(tmp_java, "w") as f:
                    f.write(runnable_code)

                subprocess.run(["javac", tmp_java], capture_output=True, text=True, timeout=30)

                exec_result = subprocess.run(
                    ["java", "-cp", thread_dir, classname],
                    capture_output=True, text=True, timeout=30)

                exec_path = parse_execution_path(exec_result.stdout)
                csc_path = execution_path_2_csc_path(exec_path, input_vars)
                condition_results = parse_path_info(csc_path)

                logger.info(f"  Execution path: {len(exec_path)} steps, {len(csc_path)} conditions")

                cct.add_sequence(condition_results, "bootstrap", test_inputs=bootstrap_inputs)
                _save_cct(cct, classname, session_id)
                generated_test_cases.append({
                    "iteration": 0,
                    "inputs": bootstrap_inputs,
                    "path_constraint": "bootstrap",
                    "status": "bootstrap",
                })
                continue
            else:
                logger.info(f"\n  [Iter {iteration}] CCT is FULL — all branches covered!")
                break

        # We have a target — Z3-solve
        path_constraint = cct.construct_path_constraint(target)
        logger.info(f"\n  [Iter {iteration}] Target: {target[-1].condition.condition_string} "
                    f"-> {'T' if target[-1].result else 'F'} "
                    f"(cnt={target[-1].condition.loop_count})")
        logger.info(f"  Path constraint: {path_constraint}")

        pc_with_constraints = add_value_constraints(path_constraint, var_types)
        from csc_engine import java_expr_to_z3, solver_check_z3
        z3_expr = java_expr_to_z3(pc_with_constraints, var_types)
        solver_result = solver_check_z3(z3_expr, var_types)

        if solver_result == "OK":
            # INFEASIBLE
            cct.mark_infeasible(target)
            _save_cct(cct, classname, session_id)
            logger.info("  -> INFEASIBLE (UNSAT)")
            generated_test_cases.append({
                "iteration": iteration,
                "inputs": None,
                "path_constraint": path_constraint,
                "status": "infeasible",
            })
            continue

        # SAT — parse inputs and execute
        new_inputs = parse_result(solver_result)
        logger.info(f"  -> SAT: {new_inputs}")

        # Execute with new inputs
        main_md = build_main_method(java_code, classname, new_inputs)
        runnable_code = insert_main_method(java_code, main_md)

        thread_dir = f"{RUNNABLE_DIR}/{session_id}/t{iteration}"
        os.makedirs(thread_dir, exist_ok=True)
        tmp_java = f"{thread_dir}/{classname}.java"
        with open(tmp_java, "w") as f:
            f.write(runnable_code)

        compile_result = subprocess.run(
            ["javac", tmp_java], capture_output=True, text=True, timeout=30)
        if compile_result.returncode != 0:
            logger.error(f"  -> Compile error: {compile_result.stderr[:200]}")
            continue

        exec_result = subprocess.run(
            ["java", "-cp", thread_dir, classname],
            capture_output=True, text=True, timeout=30)

        exec_path = parse_execution_path(exec_result.stdout)
        csc_path = execution_path_2_csc_path(exec_path, input_vars)
        condition_results = parse_path_info(csc_path)

        logger.info(f"  Execution path: {len(exec_path)} steps, {len(csc_path)} conditions")

        # Add to CCT and save
        cct.add_sequence(condition_results, f"tc_{iteration}", test_inputs=new_inputs)
        _save_cct(cct, classname, session_id)

        generated_test_cases.append({
            "iteration": iteration,
            "inputs": new_inputs,
            "path_constraint": path_constraint,
            "status": "sat",
        })

    # -------------------------------------------------------------------
    # Done — print summary
    # -------------------------------------------------------------------
    logger.info("\n" + "=" * 55)
    logger.info(f"  Done! {len(generated_test_cases)} test cases generated in {iteration} iterations.")
    logger.info("=" * 55)

    # Final CCT visualization
    cct_pkl = f"csc_tmp/{session_id}/{classname}/{classname}_cct.pkl"
    if os.path.exists(cct_pkl):
        cct = CCT.load_from_file(cct_pkl)
        if cct:
            cct.save_dot(f"csc_tmp/{session_id}/{classname}/{classname}_cct.dot")

    # Print test cases summary
    logger.info("\nGenerated Test Cases:")
    logger.info("-" * 45)
    for tc in generated_test_cases:
        status = tc["status"].upper()
        inputs = tc["inputs"] or "N/A"
        if tc["status"] == "sat":
            inputs_str = ", ".join(f"{k}={v}" for k, v in (tc["inputs"] or {}).items())
            logger.info(f"  tc_{tc['iteration']:02d}  [{status}]  {inputs_str}")
        else:
            logger.info(f"  [{status}]  (bootstrap)" if tc["status"] == "bootstrap" else f"  [{status}]")

    # Write output JSON if requested
    if args.output:
        with open(args.output, "w") as f:
            json.dump(generated_test_cases, f, indent=2)
        logger.info(f"\nTest cases written to: {args.output}")

    # Cleanup
    if not args.keep_artifacts:
        if not args.no_auto_instrument and instrumented_file != java_file:
            if os.path.exists(instrumented_file):
                os.remove(instrumented_file)
                logger.info(f"  (cleaned up {instrumented_file})")

    logger.info("\nOutput files:")
    dot_path = f"csc_tmp/{session_id}/{classname}/{classname}_cct.dot"
    log_path = f"csc_tmp/{session_id}/{classname}/csc.log"
    logger.info(f"  Log:  {log_path}")
    logger.info(f"  DOT:  {dot_path}")
    logger.info(f"  (render DOT with: dot -Tpng {dot_path} -o cct.png)")


if __name__ == "__main__":
    main()
