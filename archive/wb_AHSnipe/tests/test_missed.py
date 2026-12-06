"""Missed-deals tally: new units under your max and between your max and the
model's, counted once even when you refresh."""
import os, runpy, sys, io, contextlib
sys.argv = ["test_ui.py", sys.argv[1]]
with contextlib.redirect_stdout(io.StringIO()):
    ns = runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_ui.py"))
L = ns["L"]
L.execute(r'''
TradeSkillMasterDB = nil
TSM_API = { GetCustomPriceValue = function(src) if src == "DBRegionSaleAvg" then return 100 end end }
wb_AHSnipeDB.ledger = { start = time(), seen = {}, buys = {}, sales = {}, posts = {}, expired = {} }
wb_AHSnipeDB.caps[777] = 50
wb_AHSnipeDB.tsmPct = 0
wb_AHSnipeDB.missed = nil
local function search(list) LIST = list FIRE("COMMODITY_SEARCH_RESULTS_UPDATED", 777) end
search({ {unitPrice=40, quantity=10, numOwnerItems=0}, {unitPrice=60, quantity=20, numOwnerItems=0}, {unitPrice=200, quantity=500, numOwnerItems=0} })
search({ {unitPrice=40, quantity=10, numOwnerItems=0}, {unitPrice=60, quantity=20, numOwnerItems=0}, {unitPrice=200, quantity=500, numOwnerItems=0} })
search({ {unitPrice=40, quantity=10, numOwnerItems=0}, {unitPrice=60, quantity=20, numOwnerItems=0}, {unitPrice=70, quantity=5, numOwnerItems=0}, {unitPrice=200, quantity=500, numOwnerItems=0} })
local m = wb_AHSnipe_Model(777)
local _, sum = wb_AHSnipe_Missed(7)
print("model max", m.max, "fair", m.fair)
print("in", sum.inU, sum.inP, "out", sum.outU, sum.outP)
''')
