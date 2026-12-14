"""Data files for the trading dashboard, from the synced facts and the latest plan.

  python dashboard_data.py [--sync DIR] [--out DIR] [--names wb_AHSnipe.lua wb_Trader.lua] [--tz-hours -7]

Writes six JSON files (rows of plain values):
  daily.json    per day: realized profit, sales after the cut, spent buying, AH hours, profit per AH hour
  items.json    per item: profit and units sold (7 / 30 days), held units and cost, plan max, fair,
                Buy %, win rate, on or off and why
  buying.json   per addon (wb_AHSnipe all-time, wb_Trader so far): tries, wins, win rate, units won
  missed.json   per item: cheap units others sold under your max vs between your max and the model's
  gold.json     per day: total gold across characters at day's end (TSM's gold log + wb_Trader)
  experiments.json  per arm of every loop experiment: tries, score, chance it's best, leader or winner
                    (past experiments come from git history, so clone without --depth for them)
Profit is matched the way the core's Core.Account does it: each sale against the average
cost of what was held, after the 5% cut. Standard library only.
"""
import argparse
import collections
import datetime
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import factlog  # noqa: E402
import planner  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sync", default=factlog.DEFAULT_SYNC)
    ap.add_argument("--out", required=True)
    ap.add_argument("--names", nargs="*", default=[])
    ap.add_argument("--tsm-db", help="TradeSkillMaster.lua, for each character's gold history (PC)")
    ap.add_argument("--tz-hours", type=float, default=-7, help="your offset from UTC, for day boundaries")
    a = ap.parse_args(argv)
    tz = datetime.timezone(datetime.timedelta(hours=a.tz_hours))
    day = lambda t: datetime.datetime.fromtimestamp(t, tz).strftime("%Y-%m-%d")  # noqa: E731
    now = datetime.datetime.now(datetime.timezone.utc).timestamp()

    facts = factlog.load_facts(a.sync)
    names = planner.read_names(*a.names)
    with open(os.path.join(a.sync, "plans", "latest.json"), encoding="utf-8") as fh:
        plan = planner.int_keys(json.load(fh))
    nm = lambda i: names.get(i) or f"item {i}"  # noqa: E731

    # ---- books: realized profit per sale, spend per buy
    books = planner.books(facts)
    daily = collections.defaultdict(lambda: {"profit": 0.0, "sales": 0.0, "spent": 0, "ah_secs": 0})
    for f in facts:
        if f["kind"] == "bought" and f.get("item"):
            daily[day(f["t"])]["spent"] += f.get("total") or 0
        elif f["kind"] == "sold":
            daily[day(f["t"])]["sales"] += (f.get("gross") or 0) - (f.get("cut") or 0)
        elif f["kind"] == "v1_ah_time":
            daily[f["day"]]["ah_secs"] += f.get("secs") or 0
    for item, r in books.items():
        for t, q, p in r["sales"]:
            daily[day(t)]["profit"] += p
    # wb_Trader's own AH time: session start to end
    start = None
    for f in facts:
        if f["kind"] == "session" and not f["id"].startswith("v1"):
            if f.get("event") == "start":
                start = f["t"]
            elif f.get("event") == "end" and start:
                daily[day(start)]["ah_secs"] += f["t"] - start
                start = None
    days = sorted(daily)
    rows = []
    for d in days:
        v = daily[d]
        hrs = v["ah_secs"] / 3600
        rows.append({"day": d, "profit_g": round(v["profit"] / 10000, 2), "sales_g": round(v["sales"] / 10000, 2),
                     "spent_g": round(v["spent"] / 10000, 2), "ah_hours": round(hrs, 2),
                     "profit_per_hour_g": round(v["profit"] / 10000 / hrs, 2) if hrs >= 0.25 else None})
    since = (datetime.datetime.now(tz) - datetime.timedelta(days=45)).strftime("%Y-%m-%d")
    rows = [r for r in rows if r["day"] >= since]

    # ---- buying: wins per try for each addon
    tune = collections.Counter()
    for f in facts:
        if f["kind"] == "v1_tune":
            tune["tries"] += f["won"] + f["lost"]
            tune["wins"] += f["won"]
            tune["units"] += f["units"]
    att = {f["id"]: f for f in facts if f["kind"] == "attempt"}
    tr = collections.Counter()
    tr_item = collections.defaultdict(collections.Counter)
    for f in facts:
        if f["kind"] in ("bought", "lost") and f.get("attempt") in att:
            tr["tries"] += 1
            it = att[f["attempt"]]["item"]
            tr_item[it]["tries"] += 1
            if f["kind"] == "bought":
                tr["wins"] += 1
                tr["units"] += f.get("qty") or 0
                tr_item[it]["wins"] += 1
            else:
                tr["lost_" + (f.get("reason") or "other")] += 1
        elif f["kind"] == "gone":
            tr["gone"] += 1  # qualifying units that left before a quote could go out
    buying = []
    for label, c in (("wb_AHSnipe (all time)", tune), ("wb_Trader (so far)", tr)):
        buying.append({"addon": label, "tries": c["tries"], "wins": c["wins"], "units_won": c["units"],
                       "win_rate_pct": round(100 * c["wins"] / c["tries"], 1) if c["tries"] else None,
                       "lost_price_moved": c.get("lost_moved"), "lost_beaten": c.get("lost_beaten"),
                       "gone_before_quote": c.get("gone")})

    # ---- items
    held = plan["basis"]["costs"]
    tune_item = collections.defaultdict(collections.Counter)
    for f in facts:
        if f["kind"] == "v1_tune":
            tune_item[f["item"]]["tries"] += f["won"] + f["lost"]
            tune_item[f["item"]]["wins"] += f["won"]
    starred = set()
    fav_t = -1
    for f in facts:
        if f["kind"] == "favorites" and f["t"] >= fav_t:
            starred, fav_t = set(f["items"]), f["t"]
    items = []
    for item, p in plan["items"].items():
        r = books.get(item, {"sales": []})
        s7 = [s for s in r["sales"] if now - s[0] <= 7 * 86400]
        s30 = [s for s in r["sales"] if now - s[0] <= 30 * 86400]
        h = held.get(item)
        tries = tune_item[item]["tries"] + tr_item[item]["tries"]
        wins = tune_item[item]["wins"] + tr_item[item]["wins"]
        if not (s30 or h or item in starred):
            continue
        items.append({
            "item": nm(item), "starred": "yes" if item in starred else "",
            "profit_7d_g": round(sum(x[2] for x in s7) / 10000, 2),
            "profit_30d_g": round(sum(x[2] for x in s30) / 10000, 2),
            "sold_30d": sum(x[1] for x in s30),
            "held_units": h["units"] if h else 0, "held_cost_g": round(h["total"] / 10000, 2) if h else 0,
            "max_s": round(p["max"] / 100, 2) if p.get("max") else None,
            "fair_s": round(p["fair"] / 100, 2) if p.get("fair") else None,
            "buy_pct": round(p["buy_pct"] * 100), "tries": tries,
            "win_rate_pct": round(100 * wins / tries, 1) if tries else None,
            "status": "on" if p["enabled"] else "off",
        })
    items.sort(key=lambda x: -x["profit_30d_g"])

    # ---- missed deals
    miss = collections.defaultdict(collections.Counter)
    for f in facts:
        if f["kind"] == "v1_missed":
            m = miss[nm(f["item"])]
            m["in_units"] += f["in_units"]
            m["in_profit"] += f["in_profit"]
            m["out_units"] += f["out_units"]
            m["out_profit"] += f["out_profit"]
    missed = [{"item": k, "under_max_units": v["in_units"], "under_max_profit_g": round(v["in_profit"] / 10000, 2),
               "max_to_model_units": v["out_units"], "max_to_model_profit_g": round(v["out_profit"] / 10000, 2)}
              for k, v in miss.items() if v["in_units"] or v["out_units"]]
    missed.sort(key=lambda x: -(x["under_max_profit_g"] + x["max_to_model_profit_g"]))

    gold = gold_rows(facts, a.tsm_db, day)
    experiments = experiment_rows(facts, a.sync, nm, day,
                                  {i: p["fair"] for i, p in plan["items"].items() if p.get("fair")})

    os.makedirs(a.out, exist_ok=True)
    meta = {"plan": plan["plan_id"], "built": datetime.datetime.now(tz).strftime("%Y-%m-%d %H:%M")}
    for name, data in (("daily", rows), ("items", items), ("buying", buying), ("missed", missed),
                       ("gold", gold), ("experiments", experiments)):
        with open(os.path.join(a.out, name + ".json"), "w", encoding="utf-8") as fh:
            json.dump({"rows": data, "meta": [{"label": "Built", "value": meta["built"]},
                                              {"label": "Plan", "value": meta["plan"]}]}, fh)
        print(name, len(data), "rows")
    return 0


def experiment_specs(sync_dir):
    """Every experiment the loop has run, newest version of each id. Past ones come from git
    history of sync/loop/experiment.json (the file holds one at a time); a clone without that
    history still gives the current one."""
    path = os.path.join(sync_dir, "loop", "experiment.json")
    versions = []
    try:
        top = subprocess.run(["git", "-C", sync_dir, "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, check=True).stdout.strip()
        rel = os.path.relpath(os.path.abspath(path), top).replace(os.sep, "/")
        log = subprocess.run(["git", "-C", top, "log", "--format=%H", "--", rel],
                             capture_output=True, text=True, check=True).stdout.split()
        for h in reversed(log):  # oldest first, so later versions win
            r = subprocess.run(["git", "-C", top, "show", f"{h}:{rel}"], capture_output=True, text=True)
            if r.returncode == 0:
                try:
                    versions.append(json.loads(r.stdout))
                except ValueError:
                    pass
    except (OSError, subprocess.CalledProcessError):
        pass
    try:
        with open(path, encoding="utf-8") as fh:
            versions.append(json.load(fh))  # the working copy is the newest
    except (OSError, ValueError):
        pass
    specs = {}
    for v in versions:
        if isinstance(v, dict) and v.get("id"):
            specs[str(v["id"])] = v
    return list(specs.values())


def experiment_rows(facts, sync_dir, nm, day, fairs=None):
    """One row per arm of every experiment, scored with the planner's own math."""
    out = []
    specs = sorted(experiment_specs(sync_dir), key=lambda r: (r.get("status", "running") != "running",
                                                               -(r.get("started") or 0)))
    for raw in specs:
        status = raw.get("status", "running")
        e = planner.valid_experiment(dict(raw, status="running"))
        if not e:
            continue
        per = planner.arm_results(facts, e, fairs)
        _, p = planner.arm_weights(per, e["id"])
        scored = {n: p[n] for n in p if p[n] is not None}
        lead = max(scored, key=scored.get) if scored else None
        decided = bool(lead) and scored[lead] >= planner.SURE and all(len(per[a["name"]]) >= e["min_tries"]
                                                                       for a in e["arms"])
        items = "all" if e["all"] else ", ".join(nm(i) for i in e["items"])
        for arm in e["arms"]:
            v = per[arm["name"]]
            if arm["name"] == lead:
                result = "winner" if decided or status == "done" else "leading"
            else:
                result = ""
            out.append({
                "experiment": f'{e["id"]}: {e["name"]}', "status": status,
                "started": day(e["started"]) if e.get("started") else None,
                "setting": e["setting"], "items": items, "arm": arm["name"],
                "tries": len(v), "min_tries": e["min_tries"],
                "score": round(sum(v) / len(v), 2) if v else None,
                "chance_best_pct": None if p[arm["name"]] is None else round(100 * p[arm["name"]]),
                "result": result,
            })
    return out


def char_name(key):
    """TSM's "Name - Faction - Realm" and the addon's "Name-Realm" both become "Name"."""
    return key.split(" - ")[0].split("-")[0].strip()


def same_character(names):
    """{name: canonical name}. This client's names can have two words ("Send Funds"),
    and the addon has recorded only the first word ("Send"). A short name that matches
    the first word of exactly one full name is that character; anything ambiguous is
    left as it is rather than guessed."""
    full = {n for n in names if " " in n}
    out = {}
    for n in names:
        if n in full:
            out[n] = n
            continue
        hits = [f for f in full if f.split(" ")[0] == n]
        out[n] = hits[0] if len(hits) == 1 else n
    return out


def gold_rows(facts, tsm_db, day):
    """Total gold across characters at the end of each day: each character's last known
    gold, from TSM's gold log (history, PC) and wb_Trader's "gold" facts (both machines).
    Each character counts once, whichever source last saw it."""
    events = []
    if tsm_db and os.path.isfile(tsm_db):
        import luadata
        db = luadata.load(tsm_db).get("TradeSkillMasterDB") or {}
        for k, v in db.items():
            if k.startswith("s@") and k.endswith("@internalData@goldLog") and isinstance(v, str):
                who = char_name(k[2:].split("@")[0])
                for line in v.strip().split("\n")[1:]:
                    minute, copper = line.split(",")
                    events.append((int(minute) * 60, who, int(copper)))
    for f in facts:
        if f["kind"] == "gold" and f.get("char"):
            events.append((f["t"], char_name(f["char"]), f["copper"]))
    canon = same_character({who for _, who, _ in events})
    events = sorted((t, canon[who], c) for t, who, c in events)
    last, by_day = {}, {}
    for t, who, copper in events:
        last[who] = copper
        by_day[day(t)] = (sum(last.values()), dict(last))
    return [{"day": d, "gold": round(total / 10000, 2), "characters": len(chars)}
            for d, (total, chars) in sorted(by_day.items())]


if __name__ == "__main__":
    sys.exit(main())
