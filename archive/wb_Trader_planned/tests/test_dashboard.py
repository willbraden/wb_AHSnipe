"""Dashboard data tests: the experiments table scores arms like the planner and marks the leader."""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import dashboard_data  # noqa: E402

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)
        print("FAIL", msg)


tmp = tempfile.mkdtemp()
try:
    os.makedirs(os.path.join(tmp, "loop"))
    spec = {"id": "e9", "name": "Test", "setting": "buy_pct", "items": [1, 2],
            "arms": [{"name": "35%", "value": 0.35}, {"name": "66%", "value": 0.66}],
            "min_tries": 10, "started": 1_800_000_000, "status": "running"}
    with open(os.path.join(tmp, "loop", "experiment.json"), "w") as fh:
        json.dump(spec, fh)
    facts = []
    for k in range(30):  # 66% wins 5 units every try, 35% wins 1 unit every other try
        for arm, qty in (("35%", 1 if k % 2 else 0), ("66%", 5)):
            a = {"id": f"a{arm}{k}", "t": 1_800_000_000 + k, "kind": "attempt", "exp": "e9", "arm": arm, "item": 1}
            facts.append(a)
            if qty:
                facts.append({"id": f"b{arm}{k}", "t": a["t"] + 1, "kind": "bought", "attempt": a["id"], "qty": qty})
    names = {1: "Wool", 2: "Silk"}
    rows = dashboard_data.experiment_rows(facts, tmp, lambda i: names[i], lambda t: "2027-01-15")
    check(len(rows) == 2, f"one row per arm, got {len(rows)}")
    by = {r["arm"]: r for r in rows}
    check(by["66%"]["score"] == 5.0 and by["35%"]["score"] == 0.5, f"scores {by}")
    check(by["66%"]["tries"] == 30, "tries counted")
    check(by["66%"]["result"] == "winner" and by["35%"]["result"] == "", f"winner marked {by}")
    check(by["66%"]["items"] == "Wool, Silk", "item names")
    spec["status"] = "done"
    with open(os.path.join(tmp, "loop", "experiment.json"), "w") as fh:
        json.dump(spec, fh)
    rows = dashboard_data.experiment_rows(facts[:4], tmp, lambda i: names[i], lambda t: "d")
    check(all(r["status"] == "done" for r in rows), "done experiments still listed")
    check(dashboard_data.experiment_rows(facts, os.path.join(tmp, "none"), str, str) == [], "no file, no rows")
finally:
    shutil.rmtree(tmp)

print(f"{len(failures)} failures" if failures else "all dashboard tests passed")
sys.exit(1 if failures else 0)
