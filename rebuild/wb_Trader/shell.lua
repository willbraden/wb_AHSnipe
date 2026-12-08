-- wb_Trader game shell: the only file that talks to WoW.
--
-- It turns game events into observations, hands them to the core (core.lua),
-- carries out the one action the core returns, draws the window and keeps the
-- fact log. It makes no trading decisions of its own. On top of the core's
-- rules it checks again at the edge:
--   * quote, confirm and post only run on a key press (Core.NEEDS_PRESS)
--   * nothing that talks to the AH goes out while a message is queued, a buy or
--     post is in flight, or the AH says it isn't ready
--   * a confirm only goes out if the server's quote is at or under max_total, and
--     while the server still holds that price (when it says how long)

local ADDON, ns = ...
local Core, Facts = ns.Core, ns.Facts

local DURATION = 1          -- the shortest auction: 2 hours in this client, and the cheapest deposit
local TICK = 0.25           -- seconds between ticks while the AH is open
local BAG_IDS = { 0, 1, 2, 3, 4, 5 } -- backpack, bags, reagent bag
local POST_ERROR_WINDOW = 3 -- seconds a UI error counts against the post in flight
local SORT = { { sortOrder = (Enum and Enum.AuctionHouseSortOrder and Enum.AuctionHouseSortOrder.Price) or 0, reverseSort = false } }
local SENDS = { refresh_favorites = true, search = true, open_item = true, quote = true, confirm = true, post = true }

local S = {
  st = nil, log = nil, plan = nil,
  clock0 = 0, wall0 = 0,
  lastBrowse = nil,       -- "fav" when the browse list is the favorites list
  queued = false,         -- an AH message is waiting its turn
  ready = true,           -- the AH's throttle says it can take a message
  pendingQuote = nil,     -- { item, qty }: StartCommoditiesPurchase sent
  quoteTotal = nil,       -- { item, qty, total, left }: the server's latest quote
  pendingConfirm = nil,   -- { item, qty, total }: ConfirmCommoditiesPurchase sent
  pendingPost = nil,      -- { item, slot, qty, price, deposit, at }
  slots = {},             -- slot number -> { bag, slot } from the last bag scan
  disp = nil,             -- the latest display from the core
  errors = 0,
}
wb_Trader_State = S -- for /dump and tests

local function msg(text)
  if DEFAULT_CHAT_FRAME then DEFAULT_CHAT_FRAME:AddMessage("|cff33ff99Trader|r " .. tostring(text)) end
end

local function Now() return S.wall0 + (GetTime() - S.clock0) end

local function AH() return AuctionHouseFrame end
local function Shown(f) return f and f.IsShown and f:IsShown() end
local function get(t, ...)
  for _, k in ipairs({ ... }) do
    if type(t) ~= "table" then return nil end
    t = t[k]
  end
  return t
end

-- Item names, kept for the window and the planner's report.
local function NameOf(item)
  if not item then return nil end
  local names = wb_TraderNames
  if names[item] then return names[item] end
  local ok, n = pcall(C_Item.GetItemNameByID, item)
  if ok and n then names[item] = n return n end
end

local function IdFromName(name)
  if not name then return nil end
  local ok, id = pcall(C_Item.GetItemInfoInstant, name)
  if ok and type(id) == "number" then return id end
  for id2, n in pairs(wb_TraderNames) do if n == name then return id2 end end
end

-- The item on the open commodity page.
local function KeyOf(frame)
  local disp = frame and frame.ItemDisplay
  if disp and disp.GetItemKey then
    local k = disp:GetItemKey()
    if k then return k end
  end
  return frame and frame.itemKey
end
local function OpenItemID()
  local ah = AH()
  local cf = ah and ah.CommoditiesBuyFrame
  if Shown(cf) then
    local k = KeyOf(get(cf, "BuyDisplay")) or KeyOf(cf)
    return k and k.itemID
  end
end

-- Observations -------------------------------------------------------------------

local Do -- forward

local function Step(obs)
  if not S.st then return end
  obs.t = Now()
  local ok, action, disp, facts = pcall(Core.step, S.st, obs)
  if not ok then
    S.errors = S.errors + 1
    if S.errors <= 3 then msg("|cffff5555Error:|r " .. tostring(action)) end
    return
  end
  Facts.Append(S.log, facts, S.st.counter)
  S.disp = disp
  -- The window and chat can never stop an action: their errors are caught.
  if disp and disp.chat and wb_Trader_Chat then pcall(wb_Trader_Chat, disp.chat) end
  if wb_Trader_Render then
    local okr, err = pcall(wb_Trader_Render)
    if not okr and not S.renderErr then S.renderErr = true msg("|cffff5555Window error:|r " .. tostring(err)) end
  end
  if action and action.kind ~= "none" then Do(action, obs.kind == "press") end
  return action
end
wb_Trader_Step = Step

local function QueueState()
  if S.queued then return "queued" end
  if not S.ready then return "busy" end
  return "ready"
end
local lastQueue
local function SendQueue()
  local q = QueueState()
  if q ~= lastQueue then
    lastQueue = q
    Step({ kind = "queue", state = q })
  end
end

local function Ready()
  local ok, r = pcall(C_AuctionHouse.IsThrottledMessageSystemReady)
  return not ok or r ~= false
end

-- Seconds the server will still hold the current commodity quote, or nil if it doesn't say.
local function QuoteLeft()
  if not (C_AuctionHouse and C_AuctionHouse.GetQuoteDurationRemaining) then return nil end
  local ok, s = pcall(C_AuctionHouse.GetQuoteDurationRemaining)
  if ok and type(s) == "number" then return s end
end

-- Your auctions: once per AH visit, ask which of your units are still listed, so the
-- stock list counts what's really there (bags + listed), not units already sold whose
-- mail is unread. Sent only when the AH is idle; a press that comes meanwhile is held
-- back by the usual check, like any other request in flight.
local function SendOwned()
  if not S.ownedWanted or S.queued or S.scanning or not Ready() then return end
  if S.pendingQuote or S.pendingConfirm or S.pendingPost or (S.st and S.st.inflight) then return end
  if not (C_AuctionHouse and C_AuctionHouse.QueryOwnedAuctions) then S.ownedWanted = false return end
  if pcall(C_AuctionHouse.QueryOwnedAuctions, {}) then
    S.ownedWanted, S.ownedAt = false, Now()
    S.ready = Ready()
  end
end

local function ReadOwned()
  local ok, n = pcall(C_AuctionHouse.GetNumOwnedAuctions)
  if not ok or not n then return end
  local active = (Enum and Enum.AuctionStatus and Enum.AuctionStatus.Active) or 0
  local items = {}
  for i = 1, n do
    local okI, info = pcall(C_AuctionHouse.GetOwnedAuctionInfo, i)
    local id = okI and info and info.itemKey and info.itemKey.itemID
    if id and info.status == active then items[id] = (items[id] or 0) + (info.quantity or 0) end
  end
  S.ownedAt = nil
  Step({ kind = "owned", items = items })
end

-- Bags: plan items and anything with a cost, with each stack's slot.
local function ScanBags()
  local items, byItem = {}, {}
  S.slots = {}
  local st = S.st
  local open = st and st.ah_open
  for _, bag in ipairs(BAG_IDS) do
    local okn, n = pcall(C_Container.GetContainerNumSlots, bag)
    for slot = 1, (okn and n or 0) do
      local ok, info = pcall(C_Container.GetContainerItemInfo, bag, slot)
      local id = ok and info and info.itemID
      if id and (st.plan.items[id] or st.costs[id]) then
        local key = bag * 1000 + slot
        S.slots[key] = { bag, slot }
        local b = byItem[id]
        if not b then
          b = { item = id, count = 0, stacks = {} }
          byItem[id] = b
          items[#items + 1] = b
        end
        b.count = b.count + (info.stackCount or 1)
        b.stacks[#b.stacks + 1] = { slot = key, count = info.stackCount or 1 }
        NameOf(id)
      end
    end
  end
  for _, b in ipairs(items) do
    if open then
      local ok, d = pcall(C_AuctionHouse.CalculateCommodityDeposit, b.item, DURATION, b.count)
      if ok and d and b.count > 0 then b.deposit_each = d / b.count end
    end
  end
  Step({ kind = "bags", items = items })
end
wb_Trader_ScanBags = ScanBags

-- "Auction expired: %s" in this client's language.
local function ExpiredName(subject)
  local fmt = AUCTION_EXPIRED_MAIL_SUBJECT
  if type(fmt) ~= "string" or not subject then return nil end
  local at = fmt:find("%s", 1, true)
  if not at then return nil end
  local pre, post = fmt:sub(1, at - 1), fmt:sub(at + 2)
  if #subject > #pre + #post and subject:sub(1, #pre) == pre and (post == "" or subject:sub(-#post) == post) then
    return subject:sub(#pre + 1, #subject - #post)
  end
end

-- Mail: sales and expired auctions. mail_id uses the same key as wb_AHSnipe's
-- ledger (and the v1 import), so a mail both addons saw is counted once.
local function ScanMail()
  if not (GetInboxNumItems and GetInboxInvoiceInfo) then return end
  local rows = {}
  local okn, n = pcall(GetInboxNumItems)
  for i = 1, (okn and n or 0) do
    local info = { pcall(GetInboxInvoiceInfo, i) }
    local daysLeft = select(7, GetInboxHeaderInfo(i))
    local sent = daysLeft and math.floor(time() - (30 - daysLeft) * 86400)
    if info[1] and info[2] == "seller" and sent then
      local name, bid, deposit, consignment = info[3], info[5] or 0, info[7] or 0, info[8] or 0
      local qty = tonumber(info[12]) or 1
      local base = name and name:gsub(" %(%d+%)$", "")
      local id = IdFromName(base)
      if name and bid > 0 then
        rows[#rows + 1] = { mail_id = "mail:" .. name .. "|" .. qty .. "|" .. bid .. "|" .. math.floor(sent / 600),
          type = "sold", item = id, name = base, qty = qty, gross = bid, cut = consignment, deposit = deposit, sent = sent }
      end
    elseif info[1] and not info[2] and sent then
      local subject = select(4, GetInboxHeaderInfo(i))
      local name = ExpiredName(subject)
      if name then
        local _, itemID, _, count = GetInboxItem(i, 1)
        -- Expired subjects can carry a stack count ("Runecloth (44)"); look up the name without it.
        local base = name:gsub(" %(%d+%)$", "")
        -- No count from the item: use the subject's "(44)", else 1. The mail_id keeps
        -- count or 0 so mails already logged are not counted twice.
        local qty = count or tonumber(name:match(" %((%d+)%)$")) or 1
        rows[#rows + 1] = { mail_id = "mailx:" .. name .. "|" .. (count or 0) .. "|" .. math.floor(sent / 600),
          type = "expired", item = itemID or IdFromName(base), name = base, qty = qty, sent = sent }
      end
    end
  end
  if #rows > 0 then Step({ kind = "mail", rows = rows }) end
end

local function Listings(item)
  local okn, n = pcall(C_AuctionHouse.GetNumCommoditySearchResults, item)
  n = okn and n or 0
  local okf, full = pcall(C_AuctionHouse.HasFullCommoditySearchResults, item)
  if n == 0 and not (okf and full) then return nil end
  local tiers = {}
  for i = 1, math.min(n, 40) do
    local ok, r = pcall(C_AuctionHouse.GetCommoditySearchResultInfo, item, i)
    if ok and r then tiers[#tiers + 1] = { price = r.unitPrice, qty = r.quantity, mine = r.numOwnerItems or 0 } end
  end
  -- Every unit listed, all sellers and all tiers (the tiers above stop at 40).
  local okq, total = pcall(C_AuctionHouse.GetCommoditySearchResultsQuantity, item)
  return { kind = "listings", item = item, tiers = tiers, full = okf and full or false,
    total = okq and type(total) == "number" and total or nil }
end

local function Favorites()
  local ok, res = pcall(C_AuctionHouse.GetBrowseResults)
  local rows = {}
  for _, r in ipairs(ok and res or {}) do
    local key = r.itemKey
    local fav = key and select(2, pcall(C_AuctionHouse.IsFavoriteItem, key))
    if key and key.itemID and fav ~= false then
      rows[#rows + 1] = { item = key.itemID, min_price = r.minPrice, qty = r.totalQuantity }
      NameOf(key.itemID)
    end
  end
  return rows
end

local function SendScreen()
  local ah = AH()
  if not ah then return end
  if Shown(ah.CommoditiesSellFrame) or Shown(ah.ItemSellFrame) then
    Step({ kind = "screen", view = "sell" })
  elseif Shown(ah.CommoditiesBuyFrame) then
    Step({ kind = "screen", view = "commodity", item = OpenItemID() })
  elseif Shown(ah.BrowseResultsFrame) and S.lastBrowse == "fav" then
    Step({ kind = "screen", view = "favorites" })
  else
    Step({ kind = "screen", view = "none" })
  end
end

-- Actions --------------------------------------------------------------------------

local function Click(button)
  if button and button.Click then button:Click() return true end
end

local function BrowseRow(item)
  local ok, res = pcall(C_AuctionHouse.GetBrowseResults)
  for _, r in ipairs(ok and res or {}) do
    if r.itemKey and r.itemKey.itemID == item then return r end
  end
end

local function PostFailed(reason)
  local p = S.pendingPost
  S.pendingPost = nil
  if p then Step({ kind = "post_result", item = p.item, slot = p.slot, qty = p.qty, price = p.price, ok = false, reason = reason }) end
end

local function BuyFailed(reason)
  local c = S.pendingConfirm
  S.pendingConfirm = nil
  if c then Step({ kind = "buy_result", item = c.item, qty = c.qty, total = c.total, ok = false, reason = reason }) end
end

Do = function(a, fromPress)
  local ah = AH()
  if not ah then return end
  if (Core.NEEDS_PRESS[a.kind] and not fromPress)
      or (SENDS[a.kind] and (S.queued or not Ready() or S.pendingConfirm or S.pendingPost or S.scanning
        or (S.ownedAt and Now() - S.ownedAt < 2))) then
    -- Held back here: tell the core nothing went out, so it doesn't wait for an answer.
    S.ready = Ready()
    Step({ kind = "held_back", action = a.kind, item = a.item })
    SendQueue()
    return
  end

  if a.kind == "refresh_favorites" then
    if not Shown(ah.BrowseResultsFrame) and ah.SetDisplayMode and AuctionHouseFrameDisplayMode then
      ah:SetDisplayMode(AuctionHouseFrameDisplayMode.Buy)
    end
    S.lastBrowse = "fav"
    Click(get(ah, "SearchBar", "FavoritesSearchButton"))
  elseif a.kind == "back_to_favorites" then
    -- Shows the favorites list already loaded; sends nothing.
    if ah.SetDisplayMode and AuctionHouseFrameDisplayMode then ah:SetDisplayMode(AuctionHouseFrameDisplayMode.Buy) end
    S.lastBrowse = "fav"
    SendScreen()
  elseif a.kind == "open_item" then
    local r = BrowseRow(a.item)
    local ok = r and ah.SelectBrowseResult and pcall(ah.SelectBrowseResult, ah, r)
    if ok then
      if wb_TraderSettings.ping ~= false and PlaySound then pcall(PlaySound, (SOUNDKIT and SOUNDKIT.MAP_PING) or 3175) end
    else
      Step({ kind = "screen", view = "favorites" }) -- clears the open in flight
    end
  elseif a.kind == "search" then
    local cf = ah.CommoditiesBuyFrame
    if Shown(cf) and OpenItemID() == a.item then
      local btn = get(cf, "ItemList", "RefreshFrame", "RefreshButton")
      -- Right after a failed buy the game keeps its refresh button off for a moment (a click
      -- then sends nothing), though the AH itself is ready: search directly instead, below.
      if not (btn and btn.IsEnabled and not btn:IsEnabled()) and Click(btn) then return end
    end
    pcall(C_AuctionHouse.SendSearchQuery, C_AuctionHouse.MakeItemKey(a.item), SORT, true)
  elseif a.kind == "quote" then
    S.pendingQuote, S.quoteTotal = { item = a.item, qty = a.qty }, nil
    local ok = pcall(C_AuctionHouse.StartCommoditiesPurchase, a.item, a.qty)
    if not ok then S.pendingQuote = nil end
  elseif a.kind == "confirm" then
    local q = S.quoteTotal
    if not (q and q.item == a.item and q.qty == a.qty and q.total and q.total <= a.max_total) then
      -- The edge check failed: never send it. Tell the core it's lost.
      pcall(C_AuctionHouse.CancelCommoditiesPurchase)
      S.pendingConfirm = { item = a.item, qty = a.qty, total = q and q.total }
      BuyFailed("over_max")
      return
    end
    -- Only when the quote came with a lifetime: a client that always says 0 can't block buys.
    local left = QuoteLeft()
    if q.left and q.left > 0 and left and left <= 0 then
      pcall(C_AuctionHouse.CancelCommoditiesPurchase)
      S.pendingConfirm = { item = a.item, qty = a.qty, total = q.total }
      BuyFailed("expired")
      return
    end
    if GetMoney() < q.total then
      pcall(C_AuctionHouse.CancelCommoditiesPurchase)
      S.pendingConfirm = { item = a.item, qty = a.qty, total = q.total }
      BuyFailed("no_gold")
      return
    end
    S.pendingConfirm = { item = a.item, qty = a.qty, total = q.total }
    S.quoteTotal = nil
    local ok = pcall(C_AuctionHouse.ConfirmCommoditiesPurchase, a.item, a.qty)
    if not ok then BuyFailed("error") end
  elseif a.kind == "cancel_quote" then
    S.quoteTotal, S.pendingQuote = nil, nil
    pcall(C_AuctionHouse.CancelCommoditiesPurchase)
  elseif a.kind == "post" then
    local where = S.slots[a.slot]
    if not where then
      S.pendingPost = { item = a.item, slot = a.slot, qty = a.qty, price = a.price }
      PostFailed("moved")
      return
    end
    local loc = ItemLocation:CreateFromBagAndSlot(where[1], where[2])
    local okc, avail = pcall(C_AuctionHouse.GetAvailablePostCount, loc)
    local qty = math.min(a.qty, okc and avail or 0)
    local okd, dep = pcall(C_AuctionHouse.CalculateCommodityDeposit, a.item, DURATION, qty)
    S.pendingPost = { item = a.item, slot = a.slot, qty = qty, price = a.price, deposit = okd and dep or 0, at = GetTime() }
    if qty < 1 then PostFailed("gone") return end
    local ok, res = pcall(C_AuctionHouse.PostCommodity, loc, DURATION, qty, a.price)
    if not ok then
      PostFailed(tostring(res))
    elseif res == true then
      -- The client wants a second OK (its "price is far below" warning), so nothing went
      -- out. Say so now instead of waiting 10 s for an answer that won't come.
      pcall(C_AuctionHouse.CancelSell)
      PostFailed("needs_confirm")
    end
  elseif a.kind == "sound" then
    if PlaySound then pcall(PlaySound, (SOUNDKIT and SOUNDKIT.MAP_PING) or 3175) end
  end
end

-- Key presses ---------------------------------------------------------------------

function wb_Trader_Press(key)
  if not (S.st and S.st.ah_open) then return end
  if wb_Trader_Used then wb_Trader_Used() end
  -- The AH's busy state as of right now, not the last tick, so the core doesn't pick a
  -- send the edge check would hold back.
  S.ready = Ready()
  SendQueue()
  Step({ kind = "press", key = key or "main" })
  -- Your auctions are checked once per visit, on a press that sent nothing else.
  SendOwned()
end

function wb_Trader_SetMax(item, copper)
  if not item then return end
  Step({ kind = "setting", name = "max", item = item, value = copper })
end

-- Events ----------------------------------------------------------------------------

-- "Name-Realm", so each character's gold is kept apart. This client's names can have
-- two words ("Send Funds") and UnitName gave only "Send", so take the longest name any
-- of the name calls give. The dashboard also matches "Send" to "Send Funds" itself.
local function CharKey()
  local best
  local function try(f, ...)
    if type(f) ~= "function" then return end
    local ok, a = pcall(f, ...)
    if not ok or type(a) ~= "string" or a == "" then return end
    local name = a:gsub("%-.*$", "")
    if not best or #name > #best then best = name end
  end
  try(UnitName, "player")
  try(GetUnitName, "player", false)
  try(UnitFullName, "player")
  if not best then return nil end
  local ok, realm = pcall(GetRealmName)
  return best .. "-" .. ((ok and realm) or "")
end

local ev = CreateFrame("Frame")
local EVENTS = {
  "ADDON_LOADED", "AUCTION_HOUSE_SHOW", "AUCTION_HOUSE_CLOSED",
  "AUCTION_HOUSE_THROTTLED_MESSAGE_QUEUED", "AUCTION_HOUSE_THROTTLED_MESSAGE_SENT",
  "AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED", "AUCTION_HOUSE_THROTTLED_SYSTEM_READY",
  "AUCTION_HOUSE_THROTTLED_MESSAGE_RESPONSE_RECEIVED",
  "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED", "AUCTION_HOUSE_BROWSE_RESULTS_ADDED",
  "COMMODITY_SEARCH_RESULTS_UPDATED", "COMMODITY_PRICE_UPDATED", "COMMODITY_PRICE_UNAVAILABLE",
  "COMMODITY_PURCHASE_SUCCEEDED", "COMMODITY_PURCHASE_FAILED", "COMMODITY_PURCHASED",
  "AUCTION_HOUSE_AUCTION_CREATED", "AUCTION_HOUSE_POST_ERROR", "UI_ERROR_MESSAGE",
  "BAG_UPDATE_DELAYED", "PLAYER_MONEY", "MAIL_SHOW", "MAIL_INBOX_UPDATE", "PLAYER_ENTERING_WORLD",
  "OWNED_AUCTIONS_UPDATED",
}
for _, e in ipairs(EVENTS) do pcall(ev.RegisterEvent, ev, e) end

local hooked
local function Hook()
  local ah = AH()
  if hooked or not ah then return end
  hooked = true
  local fav = get(ah, "SearchBar", "FavoritesSearchButton")
  local search = get(ah, "SearchBar", "SearchButton")
  if fav then fav:HookScript("OnClick", function() S.lastBrowse = "fav" end) end
  if search then search:HookScript("OnClick", function() S.lastBrowse = "text" end) end
  for _, name in ipairs({ "CommoditiesBuyFrame", "ItemBuyFrame", "BrowseResultsFrame", "CommoditiesSellFrame", "ItemSellFrame" }) do
    local fr = ah[name]
    if fr and fr.HookScript then
      fr:HookScript("OnShow", function() if S.st and S.st.ah_open then SendScreen() end end)
    end
  end
end

local function Login()
  wb_TraderFacts = wb_TraderFacts or {}
  wb_TraderNames = wb_TraderNames or {}
  wb_TraderSettings = wb_TraderSettings or {}
  local machine = (type(wb_Trader_Machine) == "string" and wb_Trader_Machine ~= "") and wb_Trader_Machine or "pc"
  local plan = type(wb_TraderPlan) == "table" and wb_TraderPlan or { items = {} }
  plan.items = plan.items or {}
  S.plan = plan
  S.clock0, S.wall0 = GetTime(), time()
  S.log = Facts.Open(wb_TraderFacts, machine)
  wb_TraderFacts = S.log
  local dropped = Facts.Prune(S.log, plan, time())
  local opts = Facts.Login(S.log, plan)
  opts.names, opts.t = wb_TraderNames, Now()
  S.st = Core.new(plan, opts)
  if not plan.plan_id then
    msg("No plan yet. Run the sync (or the planner) once, then /reload.")
  elseif Core.PlanStale(S.st) then
    msg("|cffffaa00The plan is " .. math.floor((time() - plan.built) / 3600) .. " hours old.|r Maxes are cut 10% until the next sync.")
  end
  if dropped > 0 then S.pruned = dropped end
end

local tickAcc = 0
ev:SetScript("OnUpdate", function(_, elapsed)
  if not (S.st and S.st.ah_open) then return end
  tickAcc = tickAcc + (elapsed or 0)
  if tickAcc < TICK then return end
  tickAcc = 0
  S.ready = Ready()
  SendQueue()
  if S.pendingPost and GetTime() - (S.pendingPost.at or 0) > 10 then PostFailed("no_answer") end
  Step({ kind = "tick" })
end)

ev:SetScript("OnEvent", function(_, e, a1, a2)
  if e == "ADDON_LOADED" then
    if a1 == ADDON then Login() end
    return
  end
  if not S.st then return end
  if e == "AUCTION_HOUSE_SHOW" then
    Hook()
    S.queued, S.ready, lastQueue = false, Ready(), nil
    S.lastBrowse = "fav" -- the AH opens on an empty list; the first press loads favorites
    S.pendingQuote, S.quoteTotal, S.pendingConfirm, S.pendingPost = nil, nil, nil, nil
    S.ownedWanted = true
    Step({ kind = "ah_open", tab = "buy" })
    SendQueue()
    Step({ kind = "gold", copper = GetMoney(), char = CharKey() })
    ScanBags()
    SendScreen()
    if wb_Trader_ShowWindow then wb_Trader_ShowWindow(true) end
  elseif e == "OWNED_AUCTIONS_UPDATED" then
    ReadOwned()
  elseif e == "AUCTION_HOUSE_CLOSED" then
    S.pendingQuote, S.quoteTotal, S.pendingConfirm, S.pendingPost = nil, nil, nil, nil
    Step({ kind = "ah_close" })
    if wb_Trader_ShowWindow then wb_Trader_ShowWindow(false) end
  elseif e == "AUCTION_HOUSE_THROTTLED_MESSAGE_QUEUED" then
    S.queued = true
    SendQueue()
  elseif e == "AUCTION_HOUSE_THROTTLED_MESSAGE_SENT" or e == "AUCTION_HOUSE_THROTTLED_SYSTEM_READY"
      or e == "AUCTION_HOUSE_THROTTLED_MESSAGE_RESPONSE_RECEIVED" then
    if e ~= "AUCTION_HOUSE_THROTTLED_MESSAGE_RESPONSE_RECEIVED" then S.queued = false end
    S.ready = Ready()
    SendQueue()
  elseif e == "AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED" then
    S.queued = false
    S.ready = Ready()
    SendQueue()
    if S.pendingConfirm then BuyFailed("dropped") end
  elseif e == "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED" or e == "AUCTION_HOUSE_BROWSE_RESULTS_ADDED" then
    if S.lastBrowse == "fav" then Step({ kind = "favorites", rows = Favorites() }) end
  elseif e == "COMMODITY_SEARCH_RESULTS_UPDATED" then
    local obs = a1 and Listings(a1)
    if obs then
      NameOf(a1)
      Step(obs)
      if Shown(AH().CommoditiesBuyFrame) and OpenItemID() ~= S.st.item then SendScreen() end
    end
  elseif e == "COMMODITY_PRICE_UPDATED" then
    local q = S.pendingQuote
    if q then
      S.pendingQuote = nil
      local left = QuoteLeft()
      S.quoteTotal = { item = q.item, qty = q.qty, total = a2, left = left }
      Step({ kind = "quote", item = q.item, qty = q.qty, total = a2, left = left })
    end
  elseif e == "COMMODITY_PRICE_UNAVAILABLE" then
    local q = S.pendingQuote
    S.pendingQuote, S.quoteTotal = nil, nil
    if q then Step({ kind = "buy_result", item = q.item, qty = q.qty, ok = false, reason = "sold_out" }) end
  elseif e == "COMMODITY_PURCHASED" or e == "COMMODITY_PURCHASE_SUCCEEDED" then
    -- Either one ends the buy, whichever comes first. COMMODITY_PURCHASED carries the item
    -- and the units the server really gave, so a buy whose SUCCEEDED never shows up still
    -- counts, and a short fill is counted as what arrived.
    local c = S.pendingConfirm
    if not c then return end
    if e == "COMMODITY_PURCHASED" and a1 ~= c.item then return end
    S.pendingConfirm = nil
    local qty, total, asked = c.qty, c.total, nil
    if e == "COMMODITY_PURCHASED" and type(a2) == "number" and a2 > 0 and a2 ~= c.qty then
      qty, asked = a2, c.qty
      total = c.total and math.floor(c.total * a2 / c.qty + 0.5)
    end
    Step({ kind = "buy_result", item = c.item, qty = qty, total = total, ok = true, asked = asked })
  elseif e == "COMMODITY_PURCHASE_FAILED" then
    BuyFailed("beaten")
  elseif e == "AUCTION_HOUSE_AUCTION_CREATED" then
    local p = S.pendingPost
    S.pendingPost = nil
    if p then
      Step({ kind = "post_result", item = p.item, slot = p.slot, qty = p.qty, price = p.price, deposit = p.deposit, ok = true })
    end
  elseif e == "AUCTION_HOUSE_POST_ERROR" then
    if S.pendingPost then PostFailed("post_error") end
  elseif e == "UI_ERROR_MESSAGE" then
    if S.pendingPost and GetTime() - (S.pendingPost.at or 0) < POST_ERROR_WINDOW then PostFailed(tostring(a2)) end
  elseif e == "BAG_UPDATE_DELAYED" then
    ScanBags()
  elseif e == "PLAYER_MONEY" or e == "PLAYER_ENTERING_WORLD" then
    Step({ kind = "gold", copper = GetMoney(), char = CharKey() })
  elseif e == "MAIL_SHOW" or e == "MAIL_INBOX_UPDATE" then
    ScanMail()
  end
end)

ns.Shell = S
