#!/usr/bin/env python3
"""Real profit across both machines, from the data they upload to GitHub.

  git pull
  python tools/profit_report.py            (needs: pip install lupa)

Reads data/pc/ and data/deck/ (wb_AHSnipe.lua from each, TradeSkillMaster.lua
from the PC), merges the two ledgers (a sale seen on both machines counts once),
and prints the same report as /snipe profit in game, using Core.lua's own math.
"""
import contextlib, io, os, re, runpy, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    sys.argv = ["test_ui.py", os.path.join(ROOT, "Core.lua")]
    with contextlib.redirect_stdout(io.StringIO()):  # the stubbed WoW API (tests/test_ui.py)
        ns = runpy.run_path(os.path.join(ROOT, "tests", "test_ui.py"))
    L, g = ns["L"], ns["g"]
    found = []
    for machine in ("pc", "deck"):
        p = os.path.join(ROOT, "data", machine, "wb_AHSnipe.lua")
        if os.path.isfile(p):
            src = open(p, encoding="utf-8", errors="replace").read()
            L.execute(src.replace("wb_AHSnipeDB =", f"DATA_{machine} =", 1).replace("wb_AHSnipeLog =", f"LOG_{machine} =", 1))
            found.append(machine)
    tsm = os.path.join(ROOT, "data", "pc", "TradeSkillMaster.lua")
    if os.path.isfile(tsm):
        L.execute(open(tsm, encoding="utf-8", errors="replace").read())
    if not found:
        print("No data/pc or data/deck yet: run Upload AH data (PC) or the updater (Deck) first.")
        return 1
    print("Machines:", ", ".join(found))
    L.execute(r'''
local led = { start = nil, buys = {}, sales = {}, posts = {}, expired = {}, seen = {} }
local seenSale, seenExp = {}, {}
local ahDays, itemSecs = {}, {}
wb_AHSnipeLog.names = wb_AHSnipeLog.names or {}
local datas, logs = { pc = DATA_pc, deck = DATA_deck }, { pc = LOG_pc, deck = LOG_deck }
for _, m in ipairs({ "pc", "deck" }) do
  local d = datas[m]
  if type(d) == "table" then -- the stub API answers unknown names with a function
    local l = d.ledger or {}
    if l.start then led.start = math.min(led.start or l.start, l.start) end
    for _, b in ipairs(l.buys or {}) do table.insert(led.buys, b) end
    for _, p in ipairs(l.posts or {}) do table.insert(led.posts, p) end
    for _, x in ipairs(l.sales or {}) do
      local k = (x.name or "") .. "|" .. x.qty .. "|" .. (x.gross or x.net) .. "|" .. math.floor(x.ts / 600)
      if not seenSale[k] then seenSale[k] = true table.insert(led.sales, x) end
    end
    for _, x in ipairs(l.expired or {}) do
      local k = (x.name or "") .. "|" .. (x.qty or 0) .. "|" .. math.floor(x.ts / 600)
      if not seenExp[k] then seenExp[k] = true table.insert(led.expired, x) end
    end
    for day, s in pairs(d.ahDays or {}) do ahDays[day] = (ahDays[day] or 0) + s end
    for id, s in pairs(d.itemSecs or {}) do itemSecs[id] = (itemSecs[id] or 0) + s end
    for id, n in pairs(type(logs[m]) == "table" and logs[m].names or {}) do wb_AHSnipeLog.names[id] = n end
  end
end
led.start = led.start or time()
wb_AHSnipeDB.ledger, wb_AHSnipeDB.ahDays, wb_AHSnipeDB.itemSecs = led, ahDays, itemSecs
OUTPUT = {}
wb_AHSnipe_ProfitReport()
''')
    names = dict(g.wb_AHSnipeLog.names.items())
    for t in g.OUTPUT.values():
        def named(m):  # put the name in, keeping the column width
            n = "[" + names.get(int(m.group(1)), "item " + m.group(1)) + "]"
            width = len(m.group(0))
            if len(n) > width - 2:
                n = n[: width - 4] + "…]"
            return n + " " * (width - len(n))
        t = re.sub(r"\[Item (\d+)\]\s*", named, t)
        print(re.sub(r"\|c[0-9a-fA-F]{8}|\|r|\|H.-\|h|\|h", "", t).replace("AHSnipe ", "", 1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
