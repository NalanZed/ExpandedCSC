"""
Centralized logging configuration for CSC Engine.

Call ``setup_logging(debug=True)`` once at startup, then use the standard
``logging.getLogger(__name__)`` pattern in each module.
"""

import logging
import os

_initialized = False
_debug_mode = False
_file_handler = None
_console_handler = None


def setup_logging(debug: bool = False):
    """Configure console logging. Call once at startup.

    File logging is deferred until ``add_file_handler()`` is called with
    the session/classname (known after Java source is parsed).
    """
    global _initialized, _debug_mode, _console_handler
    if _initialized:
        return
    _initialized = True
    _debug_mode = debug

    console_level = logging.DEBUG if debug else logging.INFO

    # --- csc_engine root logger ---
    engine_root = logging.getLogger("csc_engine")
    engine_root.setLevel(logging.DEBUG)  # let handlers filter
    engine_root.propagate = False

    _console_handler = logging.StreamHandler()
    _console_handler.setLevel(console_level)
    _console_handler.setFormatter(logging.Formatter("%(message)s"))
    engine_root.addHandler(_console_handler)

    # cct logger defaults to INFO — CCT(debug=True) bumps it to DEBUG
    logging.getLogger("csc_engine.cct").setLevel(logging.INFO)

    # --- csc_tool logger (separate, no propagation to root) ---
    tool_logger = logging.getLogger("csc_tool")
    tool_logger.setLevel(logging.DEBUG)
    tool_logger.propagate = False

    tool_console = logging.StreamHandler()
    tool_console.setLevel(console_level)
    tool_console.setFormatter(logging.Formatter("%(message)s"))
    tool_logger.addHandler(tool_console)


def add_file_handler(session_id: str, classname: str):
    """Attach a DEBUG-level file handler for persistent logs.

    Idempotent — removes any previous file handler before adding a new one.
    Safe to call multiple times (e.g. from csc_tool.py and again from
    ``_save_cct()``).
    """
    global _file_handler

    log_dir = f"csc_tmp/{session_id}/{classname}"
    os.makedirs(log_dir, exist_ok=True)
    log_path = f"{log_dir}/csc.log"

    new_handler = logging.FileHandler(log_path, mode="a", encoding="utf-8")
    new_handler.setLevel(logging.DEBUG)
    new_handler.setFormatter(logging.Formatter(
        "[%(asctime)s] %(name)s %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))

    # Atomically swap file handlers
    old = _file_handler
    _file_handler = new_handler

    _swap_handler(logging.getLogger("csc_engine"), old, new_handler)
    _swap_handler(logging.getLogger("csc_tool"), old, new_handler)


def _swap_handler(target_logger, old_handler, new_handler):
    if old_handler is not None:
        target_logger.removeHandler(old_handler)
    target_logger.addHandler(new_handler)


def is_debug() -> bool:
    """Return True if debug mode is active."""
    return _debug_mode
