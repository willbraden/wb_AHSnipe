"""Fact log tests: the game side (facts.lua), the sync side (factlog.py) and the v1 import.

The key check: the cost basis the planner computes in Python (through Core.Account)
equals what the game rebuilds at login from its own saved rows.
"""
import os
import random
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import factlog  # noqa: E402
import import_v1  # noqa: E402

L, ns = factlog.lua_runtime()
Core, Facts = ns.Core, ns.Facts
py, to_lua = factlog.py, factlog.to_lua

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)
        print("FAIL", msg)


DAY = 86400
NOW = 1_800_000_000

# Lua that writes a table the way WoW's SavedVariables does (enough for our rows).
L.execute(r'''
function SERIALIZE(name, t)
  local out = {}
  local function key(k) if type(k) == "number" then return "[" .. k .. "]" end return string.format("[%q]", k) end
  local function val(v, ind)
    if type(v) == "table" then
      out[#out + 1] = "{\n"
      local ks = {}
      for k in pairs(v) do ks[#ks + 1] = k end
      table.sort(ks, function(a, b) return tostring(a) < tostring(b) end)
      for _, k in ipairs(ks) do
        out[#out + 1] = ind .. "\t" .. key(k) .. " = "
        val(v[k], ind .. "\t")
        out[#out + 1] = ",\n"
      end
      out[#out + 1] = ind .. "}"
    elseif type(v) == "string" then out[#out + 1] = string.format("%q", v)
    else out[#out + 1] = tostring(v) end
  end
  out[#out + 1] = name .. " = "
  val(t, "")
  out[#out + 1] = "\n"
  return table.concat(out)
end
''')


def fact(mid, n, t, kind, **kw):
    f = {"id": f"{mid}:{n}", "t": t, "kind": kind}
    f.update(kw)
    return f


# ------------------------------------------------------------- 1. open, append, counter

log = Facts.Open(to_lua(L, {"rows": [fact("pc", 5, NOW, "press"), fact("pc", 9, NOW, "press")]}), "pc")
check(log.counters["pc"] == 9, f"counter from rows: {log.counters['pc']}")
log2 = Facts.Open(to_lua(L, {"counters": {"pc": 40}, "rows": []}), "pc")
check(log2.counters["pc"] == 40, "counter kept after rows were pruned")
st = Core.new(to_lua(L, {"items": {}}), Facts.Login(log2, None))
check(st.counter == 40, f"core starts from the saved counter: {st.counter}")

# ------------------------------------------------------------- 2. login with no plan

rows = [
    fact("pc", 1, NOW, "bought", item=101, qty=10, total=1000),
    fact("pc", 2, NOW + 10, "bought", item=101, qty=10, total=2000),
    fact("pc", 3, NOW + 20, "sold", item=101, qty=5, gross=1000, cut=50, mail_id="m1"),
    fact("pc", 4, NOW + 30, "sold", item=101, qty=5, gross=1000, cut=50, mail_id="m1"),  # same mail again
    fact("pc", 5, NOW + 40, "expired", item=101, qty=2, mail_id="m2"),
]
log = Facts.Open(to_lua(L, {"rows": rows}), "pc")
o = py(Facts.Login(log, None))
check(o["costs"][101]["units"] == 15 and abs(o["costs"][101]["total"] - 2250) < 1e-6,
      f"20 at 150 avg, sell 5 once: {o['costs']}")
check(set(o["mail_seen"]) == {"m1", "m2"}, f"mail seen: {o['mail_seen']}")
check(o["counter"] == 5, "counter 5")

# ------------------------------------------------------------- 3. login on a plan basis

# The planner saw pc up to 2 and a deck buy of 10 at 50. pc's later sale counts against both.
plan = to_lua(L, {"items": {}, "basis": {
    "synced": {"pc": 2, "deck": 7},
    "costs": {101: {"units": 30, "total": 3500}},  # pc 1..2 (20 for 3000) + deck 10 for 500
    "mail_seen": {},
}})
o = py(Facts.Login(log, plan))
check(o["costs"][101]["units"] == 25, f"basis 30, then pc:3 sells 5: {o['costs']}")
check(abs(o["costs"][101]["total"] - 3500 * 25 / 30) < 1e-6, "sold at the average cost")
plan_seen = to_lua(L, {"items": {}, "basis": {
    "synced": {"pc": 2}, "costs": {101: {"units": 20, "total": 3000}}, "mail_seen": {"m1": NOW}}})
o = py(Facts.Login(log, plan_seen))
check(o["costs"][101]["units"] == 20, f"a mail the other machine already counted isn't counted again: {o['costs']}")

# ------------------------------------------------------------- 4. prune

old, new = NOW - 20 * DAY, NOW - 1 * DAY
log = Facts.Open(to_lua(L, {"rows": [
    fact("pc", 1, old, "bought", item=1, qty=1, total=1),   # old, synced -> drop
    fact("pc", 2, old, "bought", item=1, qty=1, total=1),   # old, not synced -> keep
    fact("pc", 3, new, "bought", item=1, qty=1, total=1),   # recent -> keep
]}), "pc")
dropped = Facts.Prune(log, to_lua(L, {"basis": {"synced": {"pc": 1}}}), NOW)
check(dropped == 1 and [r["id"] for r in py(log.rows)] == ["pc:2", "pc:3"], f"prune: {py(log.rows)}")
check(Facts.Prune(log, None, NOW) == 0, "no plan, nothing is pruned")
check(log.counters["pc"] == 3, "counter survives a prune")

# ------------------------------------------------------------- 5. game and planner agree

tmp = tempfile.mkdtemp()
try:
    rng = random.Random(7)
    log = Facts.Open(L.table(), "pc")
    t = NOW
    mails = 0
    for n in range(400):
        t += rng.randint(1, 600)
        item = rng.choice([101, 102, 103])
        if rng.random() < 0.6:
            f = fact("pc", n + 1, t, "bought", item=item, qty=rng.randint(1, 40), total=rng.randint(100, 9000))
        else:
            mails += 1
            mid = f"m{rng.randint(1, max(1, mails))}"  # some mail ids repeat
            f = fact("pc", n + 1, t, rng.choice(["sold", "sold", "expired"]), item=item, qty=rng.randint(1, 30),
                     gross=500, cut=25, mail_id=mid)
        Facts.Append(log, to_lua(L, [f]), n + 1)
    saved = os.path.join(tmp, "wb_Trader.lua")
    with open(saved, "w", encoding="utf-8") as fh:
        fh.write(L.globals().SERIALIZE("wb_TraderFacts", log))
    sync = os.path.join(tmp, "sync")
    n1 = factlog.write_facts(factlog.read_saved(saved), sync)
    n2 = factlog.write_facts(factlog.read_saved(saved), sync)
    check(n1 == 400 and n2 == 0, f"export writes each fact once: {n1}, {n2}")
    days = os.listdir(os.path.join(sync, "facts", "pc"))
    check(len(days) >= 2, f"one file per day: {days}")
    b = factlog.basis(factlog.load_facts(sync), now=t)
    game = py(Facts.Login(log, None))
    same = all(abs(b["costs"].get(i, {"total": 0})["total"] - c["total"]) < 0.02
               and b["costs"].get(i, {"units": 0})["units"] == c["units"]
               for i, c in game["costs"].items() if c["units"] > 0)
    check(same and len(b["costs"]) == sum(1 for c in game["costs"].values() if c["units"] > 0),
          f"planner basis = game login: {b['costs']} vs {game['costs']}")
    check(b["synced"] == {"pc": 400}, f"synced: {b['synced']}")

    # A login on that basis replays nothing and lands on the same books.
    plan = to_lua(L, {"items": {}, "basis": b})
    again = py(Facts.Login(log, plan))
    check(all(abs(again["costs"][i]["total"] - c["total"]) < 0.02 for i, c in b["costs"].items()),
          "login on the basis = the basis")
finally:
    shutil.rmtree(tmp)

# ------------------------------------------------------------- 6. v1 import

V1 = r'''
wb_AHSnipeDB = {
  ledger = { start = 1000,
    buys = { { id = 101, qty = 10, unit = 50, ts = 1100, src = "snipe", mmax = 60 } },
    posts = { { id = 101, qty = 10, price = 90, dep = 12, ts = 1200 } },
    sales = { { id = 101, name = "Thing", qty = 4, gross = 360, net = 342, dep = 5, ts = 1300 },
              { name = "Other (2)", qty = 2, gross = 100, net = 95, ts = 1310 },
              { name = "Mystery", qty = 1, gross = 10, net = 9, ts = 1320 } },
    expired = { { name = "Thing (6)", qty = 6, ts = 1400 } },
  },
  tune = { [101] = { [66] = { won = 3, lost = 1, units = 20 } } },
  mkt = { [101] = { recent = { { ts = 1250, p = 88 } } } },
  dips = { { ts = 1260, item = 101, qty = 2, low = 40, wall = 80 } },
  missed = { ["2026-11-28"] = { [101] = { inU = 5, inP = 100, outU = 2, outP = 30 } } },
  ahDays = { ["2026-11-28"] = 600 }, itemSecs = { [101] = 300 },
  caps = { [101] = 70 }, itemPct = { [101] = 66 }, minQty = 10, buyPct = 50, tsmPct = 90,
}
wb_AHSnipeLog = { names = { [202] = "Other" } }
'''
TSM = 'TradeSkillMasterDB = {\n' \
      '["r@R@internalData@csvBuys"] = "itemString,stackSize,quantity,price,otherPlayer,player,time,source\\n' \
      'i:101,1,5,40,a,b,900,Auction\\ni:101,1,10,50,a,b,1105,Auction\\ni:101,1,3,45,a,b,2000,Auction",\n' \
      '["r@R@internalData@csvSales"] = "itemString,stackSize,quantity,price,otherPlayer,player,time,source\\n' \
      'i:101,1,2,95,a,b,950,Auction\\ni:101,1,4,85,a,b,1300,Auction",\n' \
      '["f@x@internalData@pendingMail"] = { ["Mystery\\001i:303\\0011\\0019"] = 1320 },\n' \
      '}\n'
tmp = tempfile.mkdtemp()
try:
    for name, src in (("v1.lua", V1), ("tsm.lua", TSM)):
        with open(os.path.join(tmp, name), "w") as fh:
            fh.write(src)
    sync = os.path.join(tmp, "sync")
    args = ["--machine", "pc", os.path.join(tmp, "v1.lua"), "--tsm", os.path.join(tmp, "tsm.lua"),
            "--sync", sync, "--now", "5000"]
    check(import_v1.main(args) == 0, "import runs")
    check(import_v1.main(args) == 1, "second run refuses without --replace")
    check(import_v1.main(args + ["--replace"]) == 0, "--replace rebuilds")
    facts = factlog.load_facts(sync)
    by = {}
    for f in facts:
        by.setdefault(f["kind"], []).append(f)
    ids = [f["id"] for f in facts]
    check(len(ids) == len(set(ids)) and all(i.startswith("v1.pc:") for i in ids), "ids unique, machine v1.pc")
    bought = sorted((f["src"], f["qty"], f["total"]) for f in by["bought"])
    check(bought == [("hand", 3, 135), ("snipe", 10, 500), ("tsm", 5, 200)],
          f"ledger snipe, TSM before start, hand buy after (the matching TSM row is the snipe): {bought}")
    sold = {(f.get("item"), f["qty"]) for f in by["sold"]}
    check(sold == {(101, 4), (202, 2), (303, 1), (101, 2)}, f"sold ids from ledger, log names, TSM mail keys: {sold}")
    s = next(f for f in by["sold"] if f.get("item") == 101 and f["qty"] == 4)
    check(s["cut"] == 18 and s["deposit_back"] == 5 and s["mail_id"].startswith("mail:Thing|4|360|"),
          f"sale fields: {s}")
    check(by["expired"][0]["item"] == 101 and by["expired"][0]["qty"] == 6, f"expired by name: {by['expired']}")
    check(by["posted"][0]["deposit"] == 12, "posted deposit")
    check(by["v1_tune"][0]["buy_pct"] == 66 and by["v1_tune"][0]["won"] == 3, "tune")
    check(by["v1_market"][0]["price"] == 88 and by["v1_dip"][0]["wall"] == 80, "market and dips")
    check(by["v1_missed"][0]["out_profit"] == 30, "missed")
    settings = {(f["name"], f.get("item")): f["value"] for f in by["setting"]}
    check(settings[("max", 101)] == 70 and settings[("min_qty", None)] == 10, f"settings: {settings}")

    # The same sale uploaded from the Deck's saved data counts once in the basis.
    with open(os.path.join(tmp, "deck.lua"), "w") as fh:
        fh.write(V1)
    import_v1.main(["--machine", "deck", os.path.join(tmp, "deck.lua"), "--sync", sync, "--now", "5000"])
    b = factlog.basis(factlog.load_facts(sync), now=1400)
    # Bought: pc 10 + 5 tsm + 3 hand = 18, deck 10 (the deck's copy of the same ledger) = 28.
    # Sold: TSM 2 before start, the ledger's 4 once (same mail key on both machines) = 6.
    check(b["costs"][101]["units"] == 22, f"shared sale counted once: {b['costs']}")
finally:
    shutil.rmtree(tmp)

# Mail item ids from names: unique name -> id; a shared name -> the oldest unmatched post.
mf = [
    {"id": "x:1", "t": 10, "kind": "posted", "item": 7, "qty": 5, "price": 1},
    {"id": "x:2", "t": 11, "kind": "posted", "item": 8, "qty": 5, "price": 1},
    {"id": "x:3", "t": 12, "kind": "posted", "item": 7, "qty": 5, "price": 1},
    {"id": "x:4", "t": 20, "kind": "expired", "item": 7, "qty": 5, "mail_id": "mailx:Ring|5|0"},
    {"id": "x:5", "t": 30, "kind": "expired", "qty": 5, "mail_id": "mailx:Ring (5)|5|0"},
    {"id": "x:6", "t": 31, "kind": "sold", "qty": 5, "mail_id": "mail:Ring|5|50|0"},
    {"id": "x:7", "t": 32, "kind": "sold", "qty": 2, "name": "Silk Cloth", "mail_id": "mail:Silk Cloth|2|20|0"},
    {"id": "x:8", "t": 33, "kind": "expired", "qty": 1, "mail_id": "mailx:Mystery|1|0"},
]
n = factlog.fill_mail_items(mf, {7: "Ring", 8: "Ring", 9: "Silk Cloth"})
got = {f["id"]: f.get("item") for f in mf if f["kind"] != "posted"}
check(n == 3 and got == {"x:4": 7, "x:5": 8, "x:6": 7, "x:7": 9, "x:8": None},
      f"mail ids from names and posts: {n} {got}")
check(factlog.mail_name({"mail_id": "mail:A|B|1|2|3"}) == "A|B" and factlog.mail_name({"mail_id": "tsm:1|2|3"}) is None,
      "mail names come from the mail key")

# A TSM "hand" buy that is really a wb_Trader buy (same item and qty, close in time, or
# several wb_Trader buys rolled into one TSM row) is dropped; a real hand buy stays.
_fx = [
    {"id": "pc:1", "t": 1000, "kind": "bought", "item": 5, "qty": 9, "total": 90},
    {"id": "v1.pc:1", "t": 1030, "kind": "bought", "item": 5, "qty": 9, "total": 90, "src": "hand"},
    {"id": "pc:2", "t": 2000, "kind": "bought", "item": 6, "qty": 19, "total": 190},
    {"id": "pc:3", "t": 2010, "kind": "bought", "item": 6, "qty": 19, "total": 190},
    {"id": "v1.pc:2", "t": 2005, "kind": "bought", "item": 6, "qty": 38, "total": 380, "src": "hand"},
    {"id": "v1.pc:3", "t": 5000, "kind": "bought", "item": 5, "qty": 9, "total": 90, "src": "hand"},
    {"id": "v1.pc:4", "t": 1040, "kind": "bought", "item": 5, "qty": 9, "total": 90, "src": "tsm"},
]
_kept = [f["id"] for f in factlog.drop_tsm_doubles(_fx)]
check(_kept == ["pc:1", "pc:2", "pc:3", "v1.pc:3", "v1.pc:4"], f"TSM doubles of wb_Trader buys dropped: {_kept}")

# The basis keeps the newest sniped buys for each held item, oldest first; hand buys aren't lots.
_lf = [{"id": "pc:1", "kind": "bought", "item": 7, "qty": 10, "total": 100, "t": 1},
       {"id": "pc:2", "kind": "bought", "item": 7, "qty": 10, "total": 300, "t": 2},
       {"id": "pc:3", "kind": "bought", "item": 7, "qty": 5, "total": 999, "src": "hand", "t": 3}]
_lb = factlog.basis(_lf, now=10)
check(_lb["lots"].get("7") == [[10, 100], [10, 300]], f"lots in the basis: {_lb['lots']}")

print("all passed" if not failures else f"{len(failures)} failed")
sys.exit(1 if failures else 0)
