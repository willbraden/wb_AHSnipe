#!/usr/bin/env python3
"""Profit per minute on each item's page: where AH time earns and where it's spent for little.

  python press_report.py --repo <wb_AHSnipe checkout>     (after a git pull)

Reads both machines and both addons:
Time, not presses: with steady pressing, 95% of presses do nothing (the server sets the
pace), so a press count mostly measures how fast you click. Time on a page is the time
between presses there (pauses over 15 s don't count).

  - wb_Trader's facts in sync/facts/<machine>/: each press is counted for the item whose
    page it was pressed on (a page starts at the item's "seen" fact and ends with
    back to favorites); presses on the favorites list count as finding time.
  - wb_AHSnipe's log in data/<machine>/wb_AHSnipe.lua: its "key" rows are every key
    press, with the screen and item;
    buys come from its ledger, inside the time the log covers.
A press folded into one row ("rep") counts as rep presses.

Profit is expected profit: units won x (the plan's fair price after the 5% cut, minus
what was paid). It is not realized profit: that needs the sales, and most aren't in yet.
Standard library only.
"""
import argparse
import collections
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import luadata  # noqa: E402

CUT = 0.95
GAP = 15  # seconds: a longer pause between presses isn't counted as time on the page


def n_presses(row):
    return int(row.get("rep") or 1)


def trader(repo, tally):
    """wb_Trader facts from both machines into tally."""
    rows = []
    for path in glob.glob(os.path.join(repo, "sync", "facts", "*", "*.jsonl")):
        if os.path.basename(os.path.dirname(path)).startswith("v1."):
            continue  # imported wb_AHSnipe history: no presses in it
        with open(path, encoding="utf-8") as fh:
            rows += [json.loads(line) for line in fh if line.strip()]
    rows.sort(key=lambda r: r["t"])
    page = {}  # machine -> item whose page is open
    last = {}  # machine -> time of its last press, for time on each page
    for r in rows:
        m = r["id"].split(":")[0]
        k = r["kind"]
        if k in ("press", "seen") and m in last and r["t"] - last[m] < GAP:
            tally[page.get(m)]["secs"] += r["t"] - last[m]
        if k in ("press", "seen"):
            last[m] = r["t"]
        if k == "session":
            last.pop(m, None)
        if k == "seen":
            page[m] = r["item"]
        elif k == "session":
            page[m] = None
        elif k == "press" and r.get("key") == "main":
            if r.get("action_kind") in ("open_item", "refresh_favorites"):
                page[m] = None
            item = page.get(m)
            tally[item]["presses"] += n_presses(r)
            if r.get("action_kind") == "back_to_favorites":
                page[m] = None
        elif k == "attempt":
            tally[r["item"]]["tries"] += 1
        elif k == "bought":
            tally[r["item"]]["units"] += r["qty"]
            tally[r["item"]]["paid"] += r["total"]
            tally[r["item"]]["wins"] += 1
    return len(rows)


def ahsnipe(repo, tally, names):
    """wb_AHSnipe's press log and ledger from both machines into tally."""
    covered = 0
    for path in glob.glob(os.path.join(repo, "data", "*", "wb_AHSnipe.lua")):
        d = luadata.load(path)
        log = d.get("wb_AHSnipeLog") or {}
        names.update({int(k): v for k, v in (log.get("names") or {}).items()})
        rows = log.get("rows") or []
        rows = list(rows.values()) if isinstance(rows, dict) else rows
        keys = [r for r in rows if r.get("e") == "key"]  # every Snipe key press, with the screen
        if not keys:
            continue
        t0 = min(r["ts"] for r in keys if r.get("ts"))
        t1 = max(r["ts"] for r in keys if r.get("ts"))
        covered += t1 - t0
        prev = None
        for r in sorted(keys, key=lambda r: float(r.get("t") or 0)):
            item = r.get("item") if r.get("view") == "commodity" else None
            tally[item]["presses"] += n_presses(r)
            t = float(r.get("t") or 0)
            if prev and 0 < t - prev[0] < GAP:
                tally[prev[1]]["secs"] += t - prev[0]
            prev = (t, item)
        for r in rows:
            if r.get("e") == "quote_start" and r.get("item"):
                tally[r["item"]]["tries"] += 1
        buys = ((d.get("wb_AHSnipeDB") or {}).get("ledger") or {}).get("buys") or []
        buys = list(buys.values()) if isinstance(buys, dict) else buys
        for b in buys:
            if t0 <= (b.get("ts") or 0) <= t1 + 5:
                tally[b["id"]]["units"] += b["qty"]
                tally[b["id"]]["paid"] += b["qty"] * b["unit"]
                tally[b["id"]]["wins"] += 1
    return covered


def report(tally, plan, names):
    items = plan.get("items", {})
    fav = tally.pop(None, collections.Counter())
    find, find_s = fav["presses"], fav["secs"]
    out = []
    for item, c in tally.items():
        if not c["presses"] and not c["units"]:
            continue
        fair = (items.get(str(item)) or {}).get("fair")
        profit = c["units"] * fair * CUT - c["paid"] if fair else None
        out.append((item, c, profit))
    total_p = sum(c["presses"] for _, c, _ in out) + find
    total_profit = sum(p for _, _, p in out if p)

    def coins(c):
        if c is None:
            return "?"
        s = "-" if c < 0 else ""
        c = abs(round(c))
        return f"{s}{c // 10000}g {c // 100 % 100:02d}s" if c >= 10000 else f"{s}{c // 100}s {c % 100:02d}c"

    total_s = sum(c["secs"] for _, c, _ in out) + find_s
    out.sort(key=lambda x: -(x[2] or 0) / max(1, x[1]["secs"]))
    lines = [f"{'Item':<22}{'minutes':>8}{'share':>7}{'tries':>7}{'won':>6}{'units':>7}{'exp profit':>12}{'per minute':>12}"]
    for item, c, p in out:
        if c["secs"] < 60 and not c["units"]:
            continue
        per = p / (c["secs"] / 60) if (p is not None and c["secs"] >= 60) else None
        lines.append(f"{names.get(item, str(item))[:21]:<22}{c['secs'] / 60:>8.0f}{c['secs'] / total_s:>7.0%}"
                     f"{c['tries']:>7}{c['wins']:>6}{c['units']:>7}{coins(p):>12}{coins(per):>12}")
    lines.append(f"{'Favorites list':<22}{find_s / 60:>8.0f}{find_s / total_s:>7.0%}")
    lines.append("")
    lines.append(f"{total_s / 60:.0f} AH minutes, {total_p} presses ({find / max(1, total_p):.0%} on the favorites list), "
                 f"expected profit {coins(total_profit)}, {coins(total_profit / max(1, total_s / 60))} per minute overall.")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=os.path.join(HERE, "..", ".."))
    ap.add_argument("--only", choices=["trader", "ahsnipe"], help="one addon's data only")
    a = ap.parse_args(argv)
    with open(os.path.join(a.repo, "sync", "plans", "latest.json"), encoding="utf-8") as fh:
        plan = json.load(fh)
    names = {}
    tally = collections.defaultdict(collections.Counter)
    if a.only != "ahsnipe":
        trader(a.repo, tally)
    ahsnipe(a.repo, tally if a.only != "trader" else collections.defaultdict(collections.Counter), names)
    print(report(tally, plan, names))


if __name__ == "__main__":
    main()
