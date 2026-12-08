-- wb_Trader full-market scan: /trader scan asks the auction house for every listing at
-- once (C_AuctionHouse.ReplicateItems) and saves, per item, how many units are up and
-- the cheapest price tiers. The sync uploads it and the planner's report lists items
-- with many units well under TSM's sale price. It changes no max and buys nothing.
--
-- Rules it keeps (AGENTS.md):
--   * one AH request at a time: it starts only when the AH is idle, and while it waits
--     the shell holds back every other send (S.scanning)
--   * it never spends gold, so it may run from a slash command
--   * at most one scan per SCAN_EVERY seconds, remembered across reloads (the server
--     limits how often it answers; on retail it's every 15 minutes)

local _, ns = ...
local S = ns.Shell

local Scan = {
  SCAN_EVERY = 900,  -- seconds between scans
  WAIT = 90,         -- seconds to wait for the list before giving up
  CHUNK = 4000,      -- listings read per frame, so the game doesn't freeze
  TIERS = 8,         -- cheapest price tiers kept per item
  SAMPLE = 10,       -- raw rows kept, to check what the client's numbers mean
}

local function msg(text)
  if DEFAULT_CHAT_FRAME then DEFAULT_CHAT_FRAME:AddMessage("|cff33ff99Trader|r " .. tostring(text)) end
end

-- Pure parts (tested outside the game) --------------------------------------------

-- One listing: count units at buyout (copper, the whole listing). Unit price rounds up.
function Scan.Add(acc, item, count, buyout)
  if not (item and count and count > 0 and buyout and buyout > 0) then
    acc.skipped = (acc.skipped or 0) + 1
    return
  end
  local each = math.ceil(buyout / count)
  local it = acc.items[item]
  if not it then
    it = { u = 0, a = 0, p = {} }
    acc.items[item] = it
  end
  it.u, it.a = it.u + count, it.a + 1
  it.p[each] = (it.p[each] or 0) + count
  acc.rows = (acc.rows or 0) + 1
end

-- Per item: units, listings and the cheapest TIERS tiers as { price, qty }.
function Scan.Finish(acc, tiers)
  tiers = tiers or Scan.TIERS
  local out, n = {}, 0
  for item, it in pairs(acc.items) do
    local prices = {}
    for p in pairs(it.p) do prices[#prices + 1] = p end
    table.sort(prices)
    local t = {}
    for i = 1, math.min(#prices, tiers) do t[i] = { prices[i], it.p[prices[i]] } end
    out[item] = { u = it.u, a = it.a, t = t }
    n = n + 1
  end
  return out, n
end

function Scan.New() return { items = {}, rows = 0, skipped = 0 } end

-- In the game -----------------------------------------------------------------------

local reader = CreateFrame and CreateFrame("Frame")

local function Ready()
  local ok, r = pcall(C_AuctionHouse.IsThrottledMessageSystemReady)
  return not ok or r ~= false
end

local function Save(acc, total, partial)
  local items, n = Scan.Finish(acc)
  local old = type(wb_TraderScan) == "table" and wb_TraderScan or {}
  wb_TraderScan = {
    t = time(), asked_at = old.asked_at, machine = S.st and S.st.machine or "pc",
    listings = total, read = acc.rows, skipped = acc.skipped, items = items, partial = partial or nil,
    sample = acc.sample,
  }
  return n
end

local function Stop()
  S.scanning = nil
  if reader then reader:SetScript("OnUpdate", nil) end
end

local function Read()
  local okn, total = pcall(C_AuctionHouse.GetNumReplicateItems)
  total = okn and total or 0
  if total < 1 then
    Stop()
    msg("Scan: the auction house sent back nothing.")
    return
  end
  local acc, i = Scan.New(), 0
  acc.sample = {}
  S.scanning.reading = true
  reader:SetScript("OnUpdate", function()
    local stop = math.min(i + Scan.CHUNK, total)
    while i < stop do
      i = i + 1
      local r = { pcall(C_AuctionHouse.GetReplicateItemInfo, i - 1) }
      if not r[1] then
        -- The list went away (the AH closed): keep what was read.
        local n = Save(acc, total, true)
        Stop()
        msg(("Scan stopped at %d of %d listings (%d items saved). /reload to keep it."):format(i - 1, total, n))
        return
      end
      -- name, texture, count, quality, usable, level, levelType, minBid, minIncrement,
      -- buyoutPrice, bidAmount, highBidder, bidderFullName, owner, ownerFullName,
      -- saleStatus, itemID, hasAllInfo
      local count, buyout, item = r[4], r[11], r[18]
      if #acc.sample < Scan.SAMPLE and item then
        acc.sample[#acc.sample + 1] = { item = item, count = count, buyout = buyout, min_bid = r[9] }
      end
      Scan.Add(acc, item, count, buyout)
    end
    if i >= total then
      local n = Save(acc, total)
      Stop()
      msg(("Scan done: %d listings, %d items. It goes up with the next sync after a /reload."):format(acc.rows, n))
    end
  end)
end

function wb_Trader_Scan()
  local st = S.st
  if not (C_AuctionHouse and C_AuctionHouse.ReplicateItems and C_AuctionHouse.GetReplicateItemInfo) then
    msg("Scan: this client has no full-market scan.")
    return
  end
  if not (st and st.ah_open) then msg("Scan: open the auction house first.") return end
  if S.scanning then msg("Scan: already running.") return end
  if S.queued or not Ready() or S.pendingQuote or S.quoteTotal or S.pendingConfirm or S.pendingPost or st.inflight then
    msg("Scan: the auction house is busy. Try again in a moment.")
    return
  end
  wb_TraderScan = type(wb_TraderScan) == "table" and wb_TraderScan or {}
  local last = wb_TraderScan.asked_at or 0
  if time() - last < Scan.SCAN_EVERY then
    msg(("Scan: one every %d minutes. Next in %d min."):format(Scan.SCAN_EVERY / 60,
      math.ceil((Scan.SCAN_EVERY - (time() - last)) / 60)))
    return
  end
  local ok = pcall(C_AuctionHouse.ReplicateItems)
  if not ok then msg("Scan: the request failed.") return end
  wb_TraderScan.asked_at = time()
  S.scanning = { at = GetTime() }
  msg("Scanning the whole auction house. Trading pauses until it's read (up to a minute).")
  -- Give up if no list comes.
  reader:SetScript("OnUpdate", function()
    if S.scanning and not S.scanning.reading and GetTime() - S.scanning.at > Scan.WAIT then
      Stop()
      msg("Scan: no answer from the auction house.")
    end
  end)
end

if reader then
  pcall(reader.RegisterEvent, reader, "REPLICATE_ITEM_LIST_UPDATE")
  pcall(reader.RegisterEvent, reader, "AUCTION_HOUSE_CLOSED")
  reader:SetScript("OnEvent", function(_, e)
    if e == "REPLICATE_ITEM_LIST_UPDATE" then
      -- It can fire again as item info loads; the first one starts the read.
      if S.scanning and not S.scanning.reading then Read() end
    elseif e == "AUCTION_HOUSE_CLOSED" then
      if S.scanning and not S.scanning.reading then
        Stop()
        msg("Scan: the auction house closed before the list came.")
      end
    end
  end)
end

ns.Scan = Scan
return Scan
