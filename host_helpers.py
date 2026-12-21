"""Load selected device functions on a desktop without starting the board loop."""
import ast
from pathlib import Path
import types
import time
import calendar

TREE = ast.parse(Path(__file__).with_name("code.py").read_text())


def load_schedule(namespace):
    """Run the real scheduler with isolated sleep memory and a UTC test clock."""
    if namespace["time"] is not time:
        namespace["time"].localtime = time.gmtime
        namespace["time"].mktime = calendar.timegm
    namespace.update(
        TIMEZONE="UTC", NIGHT_START=23*60, NIGHT_END=8*60,
        NIGHT_INTERVAL=1800, SCHEDULE_MAGIC=0xC3,
        alarm=types.SimpleNamespace(sleep_memory=bytearray(8)),
    )
    namespace.setdefault("LOW_BATTERY_REFRESH_MINUTES", 60)
    names = {
        "timezone_spec", "timezone_info", "local_timestamp", "in_night",
        "seconds_until", "choose_delay", "remembered_schedule",
        "remember_schedule", "schedule_clock",
    }
    load_functions(namespace, *names)


def load_functions(namespace, *names):
    """Skip imports and top-level hardware setup when testing on CPython."""
    nodes = [node for node in TREE.body
             if isinstance(node, ast.FunctionDef) and node.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "code.py", "exec"), namespace)
