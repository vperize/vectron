"""A copy of the program for the tests, because it keeps its files next to itself. Import this first."""
import atexit
import os
import shutil
import sys
import tempfile

SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
APP = tempfile.mkdtemp(prefix="vector-tests-")
for name in os.listdir(SOURCE):
    if name.endswith(".py"):
        shutil.copy(os.path.join(SOURCE, name), APP)
sys.path.insert(0, APP)
for name in [name for name in os.environ if name.startswith("BRIDGE_")]:
    del os.environ[name]
os.environ.update(BRIDGE_KEY="k" * 32, BRIDGE_EXTRAS="on", BRIDGE_SKILLS="work,sight,cube,research,alerts,briefing,battery")


def clean_up():
    bridge = sys.modules.get("vector_claude_bridge")
    if bridge:
        shutil.rmtree(bridge.WORKDIR, ignore_errors=True)
    shutil.rmtree(APP, ignore_errors=True)


atexit.register(clean_up)
