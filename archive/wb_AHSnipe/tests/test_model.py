"""Price model: recency weighting, live market samples, and the trend guard
(a drop wins at once, a spike comes in slowly)."""
import os, runpy, sys, io, contextlib
sys.argv = ["test_ui.py", sys.argv[1]]
with contextlib.redirect_stdout(io.StringIO()):
    ns = runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_ui.py"))
L = ns["L"]
L.execute(r'''
TradeSkillMasterDB = nil
local now, day = time(), 86400
TSM_API = { GetCustomPriceValue = function(src, s)
  local id = tonumber(s:match("%d+"))
  if src == "DBRegionSaleAvg" then return 100 end
end }
local function sale(id, qty, each, daysAgo)
  return { id = id, qty = qty, net = qty * each * 0.95, gross = qty * each, ts = now - daysAgo * day }
end
wb_AHSnipeDB.ledger = { start = now - 30 * day, seen = {}, buys = {}, posts = {}, expired = {}, sales = {
  -- 1: steady at 150 for two weeks
  sale(1, 50, 150, 12), sale(1, 50, 150, 6), sale(1, 50, 150, 1),
  -- 2: crash: 100 a week ago, 60 in the last day
  sale(2, 200, 100, 7), sale(2, 40, 60, 1), sale(2, 40, 60, 0.5),
  -- 3: spike: 100 for weeks, 200 today
  sale(3, 200, 100, 10), sale(3, 200, 100, 5), sale(3, 30, 200, 0.2),
  -- 4: old sales at 300, then nothing for 25 days
  sale(4, 100, 300, 25),
} }
-- 5: no sales, only market samples at 80
wb_AHSnipeDB.mkt = { [5] = { h = {}, recent = { { ts = now - 3600, p = 80 }, { ts = now - 7200, p = 80 }, { ts = now - 2 * day, p = 80 } } } }
for _, id in ipairs({ 1, 2, 3, 4, 5 }) do
  local m = wb_AHSnipe_Model(id)
  print(("item%d fair %d max %d why %s"):format(id, math.floor(m.fair + 0.5), m.max, tostring(m.why)))
end
''')
