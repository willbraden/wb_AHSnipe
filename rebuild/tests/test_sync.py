"""The last sync: installs the addon's files, removes the old ones, and keeps the
schedule (tries again) when the download fails, so no machine ends up half-installed."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import sync  # noqa: E402

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)
        print("FAIL", msg)


ADDON = os.path.join(HERE, "..", "wb_Trader")
check(sorted(sync.FILES) == sorted(f for f in os.listdir(ADDON) if not f.startswith(".")),
      f"the install list is every addon file: {sorted(os.listdir(ADDON))}")

wow = tempfile.mkdtemp()
dest = os.path.join(wow, "Interface", "AddOns", "wb_Trader")
os.makedirs(dest)
for old in ("Plan.lua", "Machine.lua", "facts.lua", "scan.lua", "core.lua"):
    open(os.path.join(dest, old), "w").write("old")
local = lambda name: open(os.path.join(ADDON, name), "rb").read()
d, removed = sync.install(wow, local)
check(sorted(os.listdir(dest)) == sorted(sync.FILES), f"installed exactly the addon: {sorted(os.listdir(dest))}")
check(sorted(removed) == ["Machine.lua", "Plan.lua", "facts.lua", "scan.lua"], f"old files removed: {removed}")
check(open(os.path.join(dest, "core.lua"), "rb").read() == local("core.lua"), "core.lua replaced")


def broken(name):
    if name == "ui.lua":
        raise OSError("network down")
    return b"x"


wow2 = tempfile.mkdtemp()
try:
    sync.install(wow2, broken)
    check(False, "a failed download raises")
except OSError:
    pass
d2 = os.path.join(wow2, "Interface", "AddOns", "wb_Trader")
check(not os.listdir(d2), "a failed download writes nothing")

print("all passed" if not failures else f"{len(failures)} failed")
sys.exit(1 if failures else 0)
