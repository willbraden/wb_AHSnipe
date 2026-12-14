"""Planner tests: fair price, maxes, Buy %, hold, enabled, suggestions, and that the
game loads the Plan.lua it writes."""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import factlog  # noqa: E402
import planner  # noqa: E402

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)
        print("FAIL", msg)


NOW = 1_800_000_000
H, D = 3600, 86400
n = [0]


def F(t, kind, **kw):
    n[0] += 1
    f = {"id": f"pc:{n[0]}", "t": t, "kind": kind}
    f.update(kw)
    return f


def sales(item, price, days, per_day=3, qty=10, start=0):
    out = []
    for d in range(days):
        for k in range(per_day):
            t = NOW - start - d * D - k * 3 * H
            out.append(F(t, "sold", item=item, qty=qty, gross=price * qty, cut=price * qty // 20,
                         mail_id=f"m{item}-{d}-{k}-{start}"))
    return out


def plan_for(facts, tsm=None):
    facts = sorted(facts, key=lambda f: f["t"])
    return planner.build_plan(facts, tsm or {}, None, NOW)


# ---------------------------------------------------------------- fair price

steady = sales(1, 100, 10)
p, r = plan_for(steady, {1: {"sale": 100, "sold": 1000}})
check(abs(p["items"][1]["fair"] - 100) <= 1, f"steady fair 100: {p['items'][1]['fair']}")
check(p["items"][1]["max"] == 79, f"max = 100 x 0.95 / 1.2 = 79: {p['items'][1]['max']}")

crash = sales(2, 100, 10, start=3 * D) + sales(2, 70, 2)
p, r = plan_for(crash, {2: {"sale": 100, "sold": 1000}})
check(r[2]["why"] == "falling" and abs(p["items"][2]["fair"] - 70) <= 1,
      f"crash: {p['items'][2]['fair']} {r[2]['why']}")

spike = sales(3, 100, 10, start=3 * D) + sales(3, 150, 2)
p, r = plan_for(spike, {3: {"sale": 100, "sold": 1000}})
check(r[3]["why"] == "blend" and p["items"][3]["fair"] < 130, f"spike comes in slowly: {p['items'][3]['fair']}")

old = sales(4, 500, 5, start=40 * D)
p, r = plan_for(old, {4: {"sale": 100, "sold": 1000}})
check(p["items"][4]["fair"] == 100, f"sales over 30 days old don't count: {p['items'][4]['fair']}")

mkt = [F(NOW - k * 700, "seen", item=5, tiers=[{"price": 10, "qty": 3}, {"price": 200, "qty": 100}]) for k in range(10)]
p, r = plan_for(mkt)
check(p["items"][5]["fair"] == 200, f"market skips bait: {p['items'][5]['fair']}")
dense = [F(NOW - k * 60, "seen", item=6, tiers=[{"price": 200, "qty": 100}]) for k in range(30)]
p, r = plan_for(dense, {6: {"sale": 100}})
check(r[6]["evidence"] < 30 + 10 * 5, f"one market sample per 10 minutes: {r[6]['evidence']}")

# ---------------------------------------------------------------- maxes

base = sales(7, 100, 10)
p, r = plan_for(base + [F(NOW - D, "setting", name="max", item=7, value=60)], {7: {"sale": 100, "sold": 1000}})
check(p["items"][7]["max"] == 60, f"your max under the ceiling stands: {p['items'][7]['max']}")
p, r = plan_for(base + [F(NOW - D, "setting", name="max", item=7, value=500)], {7: {"sale": 100, "sold": 1000}})
check(p["items"][7]["max"] == 79, f"your max is capped by the ceiling: {p['items'][7]['max']}")
p, r = plan_for(base + [F(NOW - 2 * D, "setting", name="max", item=7, value=60),
                        F(NOW - D, "setting", name="max", item=7, value=None)], {7: {"sale": 100, "sold": 1000}})
check(p["items"][7]["max"] == 79, f"a cleared max falls back to the ceiling: {p['items'][7]['max']}")
p, r = plan_for(sales(8, 200, 10), {8: {"sale": 50, "sold": 1000}})
check(p["items"][8]["max"] == 45, f"TSM cap 90% of 50: {p['items'][8]['max']}")
check(p["items"][8]["ceiling"] == 45, "ceiling carried for in-game maxes")

# ---------------------------------------------------------------- Buy %

tune = [F(NOW, "v1_tune", item=9, buy_pct=35, won=5, lost=5, units=30),
        F(NOW, "v1_tune", item=9, buy_pct=66, won=4, lost=2, units=60),
        F(NOW, "v1_tune", item=9, buy_pct=85, won=1, lost=1, units=100)]
p, r = plan_for(tune)
check(p["items"][9]["buy_pct"] == 0.66, f"most units per try with 4+ tries: {p['items'][9]['buy_pct']}")
att = []
for k in range(5):
    a = F(NOW - k * 100, "attempt", item=10, qty_asked=10, buy_pct=0.85)
    att += [a, F(a["t"] + 1, "bought", attempt=a["id"], item=10, qty=10, total=100)]
p, r = plan_for(att + [F(NOW, "setting", name="buy_pct", item=10, value=35)])
check(p["items"][10]["buy_pct"] == 0.85, f"new attempts count: {p['items'][10]['buy_pct']}")
p, r = plan_for([F(NOW, "setting", name="buy_pct", item=11, value=35), F(NOW, "setting", name="buy_pct", value=40)]
                + sales(11, 100, 1))
check(p["items"][11]["buy_pct"] == 0.35 and p["default_buy_pct"] == 0.40, "your Buy % when untested")

# ---------------------------------------------------------------- hold, enabled, suggestions

p, r = plan_for(sales(12, 100, 14, per_day=2, qty=10), {12: {"sale": 100, "sold": 5000}})
it = p["items"][12]
check(19 <= it["sell_per_day"] <= 22 and it["hold_limit"] == -(-2 * it["sell_per_day"] // 1), f"hold 2 days: {it}")
p, r = plan_for(sales(13, 100, 1, per_day=1, qty=1), {13: {"sale": 100, "sold": 3000}})
check(p["items"][13]["hold_limit"] == 60, f"thin own data: 1% of market x 2 days: {p['items'][13]['hold_limit']}")

lose = [F(NOW - 10 * D, "bought", item=14, qty=50, total=50 * 200)] + sales(14, 100, 3, per_day=1, qty=5)
p, r = plan_for(lose, {14: {"sale": 100, "sold": 1000}})
check(not p["items"][14]["enabled"] and r[14]["reasons"] == ["losing"], f"losing: {r[14]}")
check(r[14]["profit14"] < 0, "loss measured at average cost")
p, r = plan_for(sales(15, 100, 3), {15: {"sale": 100, "sold": 50}})
check(not p["items"][15]["enabled"] and "slow" in r[15]["reasons"], f"slow: {r[15]}")

win = [F(NOW - 5 * D, "bought", item=16, qty=30, total=30 * 50)] + sales(16, 100, 2, per_day=1, qty=5)
favs = [F(NOW - 4 * D, "favorites", items=[1, 2]), F(NOW - D, "favorites", items=[14, 99])]
p, r = plan_for(lose + win + favs, {14: {"sale": 100, "sold": 1000}, 16: {"sale": 100, "sold": 1000}})
stars = [x["item"] for x in p["suggest"]["star"]]
unstars = [x["item"] for x in p["suggest"]["unstar"]]
check(stars == [16], f"star a profitable item you don't watch: {stars}")
check(14 in unstars, f"unstar a losing starred item: {p['suggest']['unstar']}")
check(99 in p["items"] and not p["items"][99]["enabled"], "a starred item with no data is planned, but off (no price)")
check(p["basis"]["costs"][16]["units"] == 20, f"basis in the plan: {p['basis']['costs']}")

# ---------------------------------------------------------------- the game loads it

tmp = tempfile.mkdtemp()
try:
    sync = os.path.join(tmp, "sync")
    factlog.write_facts(steady + base + tune + win + favs, sync)
    lua_path = os.path.join(tmp, "Plan.lua")
    check(planner.main(["--sync", sync, "--out-lua", lua_path, "--now", str(NOW)]) == 0, "planner runs")
    with open(os.path.join(sync, "plans", "latest.json")) as fh:
        back = planner.int_keys(json.load(fh))
    check(7 in back["items"], "json round trip keeps item ids as numbers")
    check(os.path.exists(os.path.join(sync, "plans", "report.txt")), "report written")
    L, ns = factlog.lua_runtime()
    with open(lua_path) as fh:
        L.execute(fh.read())
    plan = L.globals().wb_TraderPlan
    check(plan["items"][7].max == 79 and plan["items"][16].enabled is True, "Plan.lua loads with numeric item keys")
    log = ns.Facts.Open(L.table(), "pc")
    st = ns.Core.new(plan, ns.Facts.Login(log, plan))
    check(st.costs[16].units == 20, "the core starts from the plan's basis")
    check(not ns.Core.PlanStale(st), "fresh plan")
    st.t = NOW + 49 * H
    check(ns.Core.PlanStale(st), "stale after 48 hours")
finally:
    shutil.rmtree(tmp)

# ---------------------------------------------------------------- time on pages
# 4 minutes on item 11's page earning well, 4 on 12's earning little, 20 on favorites.
def visit(item, start, secs, won=0, paid=0):
    out = [F(start, "press", key="main", action_kind="open_item"), F(start + 0.5, "seen", item=item)]
    out += [F(start + 0.5 + k, "press", key="main", action_kind="search") for k in range(1, secs)]
    if won:
        out.append(F(start + secs - 1, "bought", item=item, qty=won, total=paid))
    out.append(F(start + secs, "press", key="main", action_kind="back_to_favorites"))
    return out
T0 = NOW - 2 * H
pagefacts = [F(T0 + k, "press", key="main", action_kind="refresh_favorites") for k in range(1200)]
pagefacts += visit(11, T0 + 2000, 240, won=100, paid=5000) + visit(12, T0 + 3000, 240, won=10, paid=900)
tsm2 = {11: {"sale": 100, "sold": 5000}, 12: {"sale": 100, "sold": 5000}}
p, r = plan_for(pagefacts, tsm2)
check(p["items"][11].get("stay") == 10 and r[11]["page_per_min"] > 0, f"good page stays 10: {p['items'][11].get('stay')} {r.get(11)}")
check(p["items"][12].get("stay") is None, f"weak page keeps the default: {p['items'][12].get('stay')}")
gapfacts = pagefacts + [F(NOW - H + k * 10, "appeared", item=11, units=5, bait=False, refreshes=r, secs=r)
                        for k, r in enumerate([2, 4, 4, 5, 6, 6, 7, 30, 3, 5])]
p, r = plan_for(gapfacts, tsm2)
check(p["items"][11].get("stay") == 7 and p["appear_hours"], f"gaps set the stay to cover 3 in 4: {p['items'][11].get('stay')}")
check("Time on item pages" in planner.report_text(p, r), "report shows page time")
pages = planner.page_time(pagefacts, NOW)
check(abs(pages[None]["secs"] - 1199) < 2 and abs(pages[11]["secs"] - 240) < 2, f"page time: {pages[None]['secs']} {pages[11]['secs']}")

# ---------------------------------------------------------------- TSM from the snapshot
tmp = tempfile.mkdtemp()
try:
    snap = os.path.join(tmp, "Snapshot.lua")
    with open(snap, "w") as fh:
        fh.write('wb_AHSnipe_Snapshot = { at = 1, tsmAt = 1700000000, region = "X",\n'
                 '  sale = {[7]=100,[8]=50}, sold = {[7]=1000.5,[8]=20} }\n')
    t, at = planner.read_snapshot(snap)
    check(t[7] == {"sale": 100, "sold": 1000.5} and at == 1700000000, f"snapshot read: {t} {at}")
    sync_dir = os.path.join(tmp, "sync")
    factlog.write_facts(base, sync_dir)
    planner.main(["--sync", sync_dir, "--snapshot", snap, "--now", str(NOW)])
    with open(os.path.join(sync_dir, "plans", "latest.json")) as fh:
        back = planner.int_keys(json.load(fh))
    check(back["items"][7]["max"] == 79 and back["tsm_as_of"] == 1700000000, f"plan from snapshot TSM: {back['items'][7]}")
finally:
    shutil.rmtree(tmp)

# ---------------------------------------------------------------- the agent loop's experiment
tmp = tempfile.mkdtemp()
try:
    sync_dir = os.path.join(tmp, "sync")
    os.makedirs(os.path.join(sync_dir, "loop"))
    exp = {"id": "e1", "name": "Smaller quotes", "setting": "buy_pct", "items": [7], "status": "running",
           "min_tries": 20, "arms": [{"name": "35%", "value": 0.35}, {"name": "66%", "value": 0.66}]}
    with open(os.path.join(sync_dir, "loop", "experiment.json"), "w") as fh:
        json.dump(exp, fh)
    with open(os.path.join(sync_dir, "loop", "status.json"), "w") as fh:
        json.dump({"line": "e1 running", "updated": NOW - H}, fh)
    tries = []
    for k in range(60):  # 35% wins 4 units on most tries, 66% wins 6 units on few
        arm = "35%" if k % 2 == 0 else "66%"
        a = F(NOW - 2 * H + k, "attempt", item=7, qty_asked=5, buy_pct=0.35 if arm == "35%" else 0.66, exp="e1", arm=arm)
        tries.append(a)
        if (arm == "35%" and k % 6 != 0) or (arm == "66%" and k % 10 == 1):
            tries.append(F(NOW - 2 * H + k + 0.5, "bought", attempt=a["id"], item=7, qty=4 if arm == "35%" else 6, total=(4 if arm == "35%" else 6) * 50))
    factlog.write_facts(base + tries, sync_dir)
    lua_path = os.path.join(tmp, "Plan.lua")
    planner.main(["--sync", sync_dir, "--out-lua", lua_path, "--now", str(NOW)])
    with open(os.path.join(sync_dir, "plans", "latest.json")) as fh:
        lp = planner.int_keys(json.load(fh))["loop"]
    arms = {a["name"]: a for a in lp["exp"]["arms"]}
    check(lp["status"] == "e1 running" and arms["35%"]["tries"] == 30 and arms["66%"]["tries"] == 30,
          f"loop block: status and tries: {lp}")
    check(lp["exp"]["leader"] == "35%" and lp["exp"]["decided"] and arms["35%"]["weight"] > arms["66%"]["weight"] >= 0.09,
          f"35% leads, gets more tries, 66% keeps a floor: {arms}")
    L, ns = factlog.lua_runtime()
    with open(lua_path) as fh:
        L.execute(fh.read())
    e = L.globals().wb_TraderPlan.loop.exp
    check(e["items"][1] == 7 and e["arms"][1]["name"] == "35%", "the game reads the experiment from Plan.lua")
    with open(os.path.join(sync_dir, "loop", "baseline.json"), "w") as fh:
        json.dump({"buy_pct": {"7": 0.42}, "sell_markup": {"7": 0.5}}, fh)
    planner.main(["--sync", sync_dir, "--now", str(NOW)])
    with open(os.path.join(sync_dir, "plans", "latest.json")) as fh:
        p7 = planner.int_keys(json.load(fh))["items"][7]
    check(p7["buy_pct"] == 0.42 and p7["sell_markup"] == 0.1, f"baseline winners applied, clamped: {p7}")
    with open(os.path.join(sync_dir, "plans", "latest.json")) as fh:
        src = json.load(fh)["loop_src"]
    check(src == planner.loop_digest(sync_dir), "plan records the loop files' fingerprint")
    with open(os.path.join(sync_dir, "loop", "status.json"), "w") as fh:
        json.dump({"line": "changed", "updated": NOW}, fh)
    check(src != planner.loop_digest(sync_dir), "fingerprint changes with the loop files")
    # Out-of-range or broken experiment files are ignored.
    for bad in ({**exp, "arms": [{"name": "x", "value": 2.0}, {"name": "y", "value": 0.5}]},
                {**exp, "setting": "max"}, {**exp, "arms": exp["arms"][:1]}, {**exp, "status": "done"}):
        with open(os.path.join(sync_dir, "loop", "experiment.json"), "w") as fh:
            json.dump(bad, fh)
        check("exp" not in (planner.loop_block([], sync_dir) or {}), f"bad experiment ignored: {bad}")
finally:
    shutil.rmtree(tmp)

# list_age experiments: valid from 1 to 5 s, scored on units won per try, baseline clamped.
age_exp = {"id": "e3", "name": "List age", "setting": "list_age", "items": [7], "status": "running",
           "arms": [{"name": "1s", "value": 1}, {"name": "3s", "value": 3}]}
ve = planner.valid_experiment(age_exp)
check(ve and ve["setting"] == "list_age", f"list_age experiment is valid: {ve}")
check(planner.valid_experiment({**age_exp, "arms": [{"name": "0s", "value": 0}, {"name": "3s", "value": 3}]}) is None
      and planner.valid_experiment({**age_exp, "arms": [{"name": "9s", "value": 9}, {"name": "3s", "value": 3}]}) is None,
      "list_age arms outside 1..5 s are refused")
a1 = F(NOW - H, "attempt", item=7, qty_asked=5, buy_pct=0.5, exp="e3", arm="1s", list_age=0.8)
a2 = F(NOW - H + 1, "attempt", item=7, qty_asked=5, buy_pct=0.5, exp="e3", arm="3s", list_age=2.6)
won = F(NOW - H + 0.5, "bought", attempt=a1["id"], item=7, qty=4, total=400)
per = planner.arm_results([a1, a2, won], ve)
check(per == {"1s": [4], "3s": [0]}, f"no fair price: arms scored on units won: {per}")
per = planner.arm_results([a1, a2, won], ve, {7: 200})
check(per == {"1s": [3.6], "3s": [0.0]}, f"with a fair price: arms scored on profit won, in silver: {per}")
tmp = tempfile.mkdtemp()
try:
    sync_dir = os.path.join(tmp, "sync")
    os.makedirs(os.path.join(sync_dir, "loop"))
    with open(os.path.join(sync_dir, "loop", "baseline.json"), "w") as fh:
        json.dump({"list_age": {"7": 9}}, fh)
    check(planner.read_baseline(sync_dir) == {"list_age": {7: 5}}, f"baseline list_age clamped: {planner.read_baseline(sync_dir)}")
    factlog.write_facts(base, sync_dir)
    planner.main(["--sync", sync_dir, "--now", str(NOW)])
    with open(os.path.join(sync_dir, "plans", "latest.json")) as fh:
        p7 = planner.int_keys(json.load(fh))["items"][7]
    check(p7.get("list_age") == 5, f"baseline list_age goes in the plan: {p7}")
finally:
    shutil.rmtree(tmp)

# ---------------------------------------------------------------- expired mails logged with qty 0
x1 = F(NOW - H, "expired", item=7, qty=0, mail_id="mailx:Runecloth (44)|0|3000000")
x2 = F(NOW - H, "expired", qty=0, name="Thick Leather", mail_id="mailx:Thick Leather|0|3000000")
x3 = F(NOW - H, "expired", item=7, qty=20, mail_id="mailx:Silk Cloth (29)|20|3000000")
x4 = F(NOW - H, "expired", item=7, mail_id="mailx:Wool Cloth (0)|0|3000000")
filled = factlog.fill_expired_qty([x1, x2, x3, x4])
check(filled == 3 and (x1["qty"], x2["qty"], x3["qty"], x4["qty"]) == (44, 1, 20, 1),
      f"expired qty 0 filled from the subject, else 1: {filled} {(x1['qty'], x2['qty'], x3['qty'], x4['qty'])}")
check(x1["mail_id"] == "mailx:Runecloth (44)|0|3000000", "expired mail_id is left as it was")
# A filled expired mail now takes its post in a sell_markup experiment.
sell_exp = planner.valid_experiment({"id": "e4", "name": "Markup", "setting": "sell_markup", "items": [7],
                                     "status": "running", "arms": [{"name": "0", "value": 0}, {"name": "3", "value": 0.03}]})
p1 = F(NOW - 3 * H, "posted", item=7, qty=44, exp="e4", arm="3")
p2 = F(NOW - 3 * H, "posted", item=7, qty=10, exp="e4", arm="0")
xe = F(NOW - H, "expired", item=7, qty=0, mail_id="mailx:Runecloth (44)|0|3000001")
factlog.fill_expired_qty([xe])
per = planner.arm_results([p1, p2, xe], sell_exp)
check(per == {"0": [1.0], "3": [0.0]}, f"filled expired mail scores its post as expired: {per}")

# ---------------------------------------------------------------- full-market scan leads
scan = {"t": 1000, "machine": "pc", "read": 50, "items": {
    "1": {"u": 100, "a": 5, "t": [[50, 10], [65, 20], [90, 70]]},   # TSM 100: 30 cheap
    "2": {"u": 10, "a": 1, "t": [[10, 10]]},                         # sells too little
    "3": {"u": 5, "a": 1, "t": [[95, 5]]},                           # nothing cheap
    "4": {"u": 3, "a": 1, "t": [[1, 3]]},                            # no TSM price
}}
tsmS = {1: {"sale": 100, "sold": 500}, 2: {"sale": 1000, "sold": 5}, 3: {"sale": 100, "sold": 500}}
leads = planner.scan_leads(scan, tsmS, {1: {"enabled": True}})
check(len(leads) == 1 and leads[0]["item"] == 1 and leads[0]["units"] == 30, f"scan leads: only cheap, liquid items: {leads}")
check(leads and leads[0]["gain"] == int(10 * (95 - 50) + 20 * (95 - 65)) and leads[0]["plan"] == "on",
      f"scan leads: gold on the table after the cut: {leads}")
lines = planner.scan_lines(scan, leads, {1: "Thing"}, now=1000 + 3600)
check(any("Market scan (pc, 1h old" in x for x in lines) and any(x.strip().startswith("Thing") for x in lines),
      f"scan report lines: {lines}")
check(planner.scan_lines(None, [], {}) == [], "no scan: no section")

# ---------------------------------------------------------------- TSM names fill unnamed ids
tmp_n = tempfile.mkdtemp()
try:
    trader = os.path.join(tmp_n, "wb_Trader.lua")
    with open(trader, "w") as fh:
        fh.write('wb_TraderNames = { [2447] = "Peacebloom" }\n')
    tsm_lua = os.path.join(tmp_n, "TradeSkillMaster.lua")
    with open(tsm_lua, "w") as fh:
        fh.write('TradeSkillMasterDB = {\n'
                 '["f@x@internalData@pendingMail"] = { ["Arthas\' Tears\\001i:8836\\0012\\00150"] = 1320,'
                 ' ["Old Name\\001i:2447\\0011\\0019"] = 1 },\n}\n')
    nm = planner.read_names(trader, tsm_lua, os.path.join(tmp_n, "missing.lua"))
    check(nm.get(8836) == "Arthas' Tears", f"TSM names: an item the addons never saw gets its name: {nm}")
    check(nm.get(2447) == "Peacebloom", f"TSM names: the addons' own name wins: {nm}")
    check(planner.read_names(trader) == {2447: "Peacebloom"}, "TSM names: no TSM file, addon names only")
    sold = [{"kind": "sold", "t": 100, "id": "s1", "name": "Arthas' Tears", "qty": 2}]
    factlog.fill_mail_items(sold, nm)
    check(sold[0].get("item") == 8836, f"TSM names: a mail with only a name gets its id: {sold}")
finally:
    shutil.rmtree(tmp_n)

print("all passed" if not failures else f"{len(failures)} failed")
sys.exit(1 if failures else 0)
