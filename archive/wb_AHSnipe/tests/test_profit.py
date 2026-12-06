"""Real profit: sales matched to buys oldest-first, lost deposits on expired
auctions, AH time per hour, and the lose / stock flags."""
import os, re, runpy, sys, io, contextlib
sys.argv = ["test_ui.py", sys.argv[1]]
with contextlib.redirect_stdout(io.StringIO()):
    ns = runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_ui.py"))
L, g = ns["L"], ns["g"]
L.execute(r'''
TradeSkillMasterDB = nil
local now = time()
local day = 86400
wb_AHSnipeDB.ledger = { start = now - 20 * day, seen = {},
  buys = {
    { id = 1, qty = 100, unit = 100, ts = now - 10 * day },   -- sells at 150 net: +50 each
    { id = 2, qty = 50, unit = 300, ts = now - 10 * day },    -- sells at 250 net: losing
    { id = 3, qty = 500, unit = 10, ts = now - 9 * day },     -- barely sells: overstocked
  },
  sales = {
    { id = 1, qty = 60, net = 60 * 150, ts = now - 5 * day },
    { id = 2, qty = 20, net = 20 * 250, ts = now - 3 * day },
    { id = 3, qty = 9, net = 9 * 20, ts = now - 2 * day },
  },
  posts = {
    { id = 1, qty = 40, price = 160, dep = 120, ts = now - 2 * day },
  },
  expired = {
    { id = 1, qty = 40, ts = now - 1 * day },
  },
}
wb_AHSnipeDB.ahDays = { [date("%Y-%m-%d", now - day)] = 7200 }
wb_AHSnipeDB.itemSecs = { [1] = 1800 }
local c = wb_AHSnipe_BuildProfit()
local i1, i2, i3 = c.items[1], c.items[2], c.items[3]
print("item1 profit", i1.profit, "onHand", i1.onHand, "depLost", i1.depLost)
print("item2 profit", i2.profit, "flag", i2.flag)
print("item3 flag", i3.flag, "onHand", i3.onHand)
print("total", c.total, "depLost", c.depLost, "ahSecs", c.ahSecs)
OUTPUT = {}
wb_AHSnipe_ProfitReport()
''')
for t in g.OUTPUT.values():
    print(re.sub(r"\|c[0-9a-fA-F]{8}|\|r|\|H.-\|h|\|h", "", t))
