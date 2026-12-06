"""Every module can be imported on its own, first: no circular imports hidden by the order in
which the app or other tests happen to import them."""

import os
import subprocess
import sys
from pathlib import Path

import catenax_simplified

PACKAGE = Path(catenax_simplified.__file__).parent

# Each module is imported with no module of the app loaded yet (third-party ones stay cached).
SCRIPT = """
import importlib, sys
failed = []
for name in sys.argv[1:]:
    for loaded in [m for m in sys.modules if m.split(".")[0] == "catenax_simplified"]:
        del sys.modules[loaded]
    try:
        importlib.import_module(name)
    except Exception as exc:
        failed.append(f"{name}: {type(exc).__name__}: {exc}")
print("\\n".join(failed))
sys.exit(1 if failed else 0)
"""


def _modules() -> list[str]:
    names = []
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(PACKAGE.parent).with_suffix("")
        if "migrations" in relative.parts:
            continue  # Alembic scripts, loaded by Alembic
        parts = relative.parts[:-1] if relative.name == "__init__" else relative.parts
        names.append(".".join(parts))
    return names


def test_every_module_imports_on_its_own(tmp_path):
    modules = _modules()
    assert "catenax_simplified.dataspace.notifications" in modules
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("CXS_")}
    # main.py builds the app at import.
    env |= {"CXS_OWN_BPNL": "BPNL000000000T1A", "CXS_DATABASE_URL": "sqlite:///:memory:"}
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT, *modules],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,  # no developer's .env
        timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
