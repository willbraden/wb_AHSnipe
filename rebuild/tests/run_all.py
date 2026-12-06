"""Run every wb_Trader test. Needs: pip install lupa"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
bad = 0
for name in ("test_core.py", "test_facts.py", "test_planner.py", "test_shell.py", "test_sync.py",
             "test_dashboard.py"):
    r = subprocess.run([sys.executable, os.path.join(HERE, name)], capture_output=True, text=True)
    last = (r.stdout.strip().splitlines() or ["(no output)"])[-1]
    print(f"{name:16} {'ok' if r.returncode == 0 else 'FAILED'}  {last}")
    if r.returncode != 0:
        bad += 1
        print(r.stdout[-2000:], r.stderr[-2000:])
sys.exit(1 if bad else 0)
