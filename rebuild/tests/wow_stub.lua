-- A stubbed WoW API with a small simulated auction house, for testing the shell.
-- The sim answers the shell's calls with the events the real client sends, a
-- little later (SIM.delay), and records every call so tests can check the rules.

local function noop() end

-- Frames ----------------------------------------------------------------------
local Frame = {}
local frameMT
FRAMES = {}
local function NewFrame(kind, name, parent)
  local f = setmetatable({ _kind = kind, _shown = true, _text = "", _scripts = {}, _hooks = {}, _events = {}, _parent = parent }, frameMT)
  if name then _G[name] = f end
  FRAMES[#FRAMES + 1] = f
  return f
end
function Frame:SetText(t) self._text = t or "" end
function Frame:GetText() return self._text end
function Frame:Show()
  local was = self._shown
  self._shown = true
  if not was then for _, fn in ipairs(self._hooks.OnShow or {}) do fn(self) end end
end
function Frame:Hide() self._shown = false end
function Frame:SetShown(v) if v then self:Show() else self:Hide() end end
function Frame:IsShown() return self._shown end
function Frame:CreateFontString() return NewFrame("FontString", nil, self) end
function Frame:CreateTexture() return NewFrame("Texture", nil, self) end
function Frame:SetScript(k, fn) self._scripts[k] = fn end
function Frame:GetScript(k) return self._scripts[k] end
function Frame:HookScript(k, fn) self._hooks[k] = self._hooks[k] or {}; table.insert(self._hooks[k], fn) end
function Frame:RegisterEvent(e) self._events[e] = true end
function Frame:HasFocus() return false end
function Frame:GetChecked() return self._checked end
function Frame:SetChecked(v) self._checked = v end
function Frame:Click() for _, fn in ipairs(self._hooks.OnClick or {}) do fn(self) end if self._onclick then self._onclick(self) end end
function Frame:GetHeight() return self._h or 0 end
function Frame:SetHeight(h) self._h = h end
local VERBS = { "Set", "Get", "Enable", "Register", "Clear", "Start", "Stop", "Is" }
frameMT = { __index = function(_, k)
  if Frame[k] then return Frame[k] end
  if type(k) ~= "string" then return nil end
  for _, v in ipairs(VERBS) do if k:sub(1, #v) == v then return noop end end
end }
TEMPLATES = { ButtonFrameTemplate = true } -- set to {} to test a client without it
function CreateFrame(kind, name, parent, template)
  local f = NewFrame(kind, name, parent)
  if template == "ButtonFrameTemplate" and TEMPLATES.ButtonFrameTemplate then
    f.TitleContainer = NewFrame("Frame", nil, f)
    f.TitleContainer.TitleText = f:CreateFontString()
    f.PortraitContainer = NewFrame("Frame", nil, f)
    f.Inset = NewFrame("Frame", nil, f)
    f.CloseButton = NewFrame("Button", nil, f)
  end
  return f
end
function ButtonFrameTemplate_HidePortrait(f) f.PortraitContainer:Hide() end
UIParent = NewFrame("Frame", "UIParent")

function FIRE(e, ...)
  for _, f in ipairs(FRAMES) do
    if f._events[e] and f._scripts.OnEvent then f._scripts.OnEvent(f, e, ...) end
  end
end
function UPDATE(elapsed)
  for _, f in ipairs(FRAMES) do
    if f._scripts.OnUpdate then f._scripts.OnUpdate(f, elapsed) end
  end
end

-- Globals -----------------------------------------------------------------------
NOW = 1000
WALL = 1800000000
GetTime = function() return NOW end
time = function() return math.floor(WALL + NOW) end
MONEY = 50000000
GetMoney = function() return MONEY end
UnitName = function() return "Tester" end
GetRealmName = function() return "Realm" end
CHAT = {}
DEFAULT_CHAT_FRAME = { AddMessage = function(_, m) CHAT[#CHAT + 1] = m end }
print = function(...) CHAT[#CHAT + 1] = table.concat({ ... }, " ") end
SlashCmdList = {}
Enum = { AuctionHouseSortOrder = { Price = 0 } }
SOUNDKIT = { MAP_PING = 3175 }
PlaySound = noop
ATLASES = {
  ["Legacy-Challenge-Cards-Disable"] = { width = 552, height = 121 },
  ["Legacy-Challenge-Cards-tiled-top-Disable"] = { width = 552, height = 34 },
  ["Legacy-Challenge-Cards-tiled-vertical-Disable"] = { width = 552, height = 102 },
  ["Legacy-Challenge-Cards-tiled-bottom-disable"] = { width = 552, height = 82 },
  ["Legacy-Challenge-Cards-selected"] = { width = 552, height = 121 },
  ["Legacy-Challenge-Cards-Ribbon-Blue-Disable"] = { width = 466, height = 46 },
  ["Legacy-Challenge-Cards"] = { width = 552, height = 121 },
  ["Legacy-Challenge-Cards-Ribbon-Blue"] = { width = 466, height = 46 },
}
C_Texture = { GetAtlasInfo = function(name) return ATLASES[name] end }

AUCTION_EXPIRED_MAIL_SUBJECT = "Auction expired: %s"
AuctionHouseFrameDisplayMode = { Buy = 1 }
ItemLocation = { CreateFromBagAndSlot = function(_, bag, slot) return { bag = bag, slot = slot } end }

-- The simulated auction house -----------------------------------------------------
SIM = {
  owned = {},          -- your auctions: { {itemKey = {itemID}, quantity, status (0 listed, 1 sold)}, ... }
  books = {},          -- [item] = { {price, qty, mine}, ... } cheapest first
  favorites = {},      -- item ids starred
  names = {},
  queued = false,      -- an AH message is waiting its turn
  ready = true,
  delay = 0.3,
  later = {},          -- { at, fn }
  calls = {},          -- every C_AuctionHouse call: { name, args, pressing, queued, ready, confirm_pending, post_pending }
  pressing = false,
  quote = nil,         -- { item, qty, total }
  confirming = nil,
  posting = nil,
  bags = {},           -- [bag] = { [slot] = { itemID, stackCount } }
  inbox = {},
  rng = nil,
  move_quote = 0,      -- added to the quote total (to test price moves)
  fail_confirm = false,
  queue_chance = 0,    -- chance a send gets queued first
  win_chance = 1,
}
local function After(dt, fn) table.insert(SIM.later, { at = NOW + dt, fn = fn }) end
function PUMP(dt)
  local target = NOW + dt
  while true do
    table.sort(SIM.later, function(a, b) return a.at < b.at end)
    local nxt = SIM.later[1]
    if not nxt or nxt.at > target then break end
    table.remove(SIM.later, 1)
    NOW = math.max(NOW, nxt.at)
    nxt.fn()
  end
  NOW = target
  if not SIM.no_tick then UPDATE(dt) end
end

local function Rand() return SIM.rng and SIM.rng() or 0.5 end

-- Every send goes through here: record it, maybe queue it, then answer.
local function Send(name, args, answer)
  table.insert(SIM.calls, { name = name, args = args, pressing = SIM.pressing, queued = SIM.queued, ready = SIM.ready,
    confirm_pending = SIM.confirming ~= nil, post_pending = SIM.posting ~= nil, at = NOW })
  local wait = SIM.delay
  if Rand() < SIM.queue_chance then
    SIM.queued = true
    FIRE("AUCTION_HOUSE_THROTTLED_MESSAGE_QUEUED")
    wait = wait + 0.5
    After(0.5, function() SIM.queued = false FIRE("AUCTION_HOUSE_THROTTLED_MESSAGE_SENT") end)
  else
    FIRE("AUCTION_HOUSE_THROTTLED_MESSAGE_SENT")
  end
  After(wait, answer)
end
local function Note(name, args)
  table.insert(SIM.calls, { name = name, args = args, pressing = SIM.pressing, queued = SIM.queued, ready = SIM.ready,
    confirm_pending = SIM.confirming ~= nil, post_pending = SIM.posting ~= nil })
end

local function BookTotal(item, qty)
  local left, total = qty, 0
  for _, t in ipairs(SIM.books[item] or {}) do
    local q = math.min(left, t.qty - (t.mine or 0))
    if q > 0 then total, left = total + q * t.price, left - q end
    if left == 0 then break end
  end
  return left == 0 and total or nil
end

local function Take(item, qty)
  local left = qty
  for _, t in ipairs(SIM.books[item] or {}) do
    local q = math.min(left, t.qty - (t.mine or 0))
    t.qty, left = t.qty - q, left - q
  end
  local keep = {}
  for _, t in ipairs(SIM.books[item] or {}) do if t.qty > 0 then keep[#keep + 1] = t end end
  SIM.books[item] = keep
end

function COUNT(item)
  local n = 0
  for _, bag in pairs(SIM.bags) do for _, s in pairs(bag) do if s.itemID == item then n = n + s.stackCount end end end
  return n
end
function TAKE(item, qty)
  for b = 0, 5 do
    for slot = 1, 16 do
      local s = SIM.bags[b] and SIM.bags[b][slot]
      if qty > 0 and s and s.itemID == item then
        local q = math.min(qty, s.stackCount)
        s.stackCount, qty = s.stackCount - q, qty - q
        if s.stackCount <= 0 then SIM.bags[b][slot] = nil end
      end
    end
  end
end
function GIVE(item, qty)
  for bag = 0, 4 do
    SIM.bags[bag] = SIM.bags[bag] or {}
    for slot = 1, 16 do
      local s = SIM.bags[bag][slot]
      if s and s.itemID == item and s.stackCount < 200 then
        local add = math.min(qty, 200 - s.stackCount)
        s.stackCount, qty = s.stackCount + add, qty - add
      elseif not s then
        local add = math.min(qty, 200)
        SIM.bags[bag][slot], qty = { itemID = item, stackCount = add }, qty - add
      end
      if qty <= 0 then return end
    end
  end
end

-- The AH frame ----------------------------------------------------------------------
local ah = NewFrame("Frame", "AuctionHouseFrame")
ah._shown = false
ah.SearchBar = { FavoritesSearchButton = NewFrame("Button"), SearchButton = NewFrame("Button") }
ah.BrowseResultsFrame = NewFrame("Frame")
ah.CommoditiesBuyFrame = NewFrame("Frame")
ah.CommoditiesBuyFrame._shown = false
ah.CommoditiesBuyFrame.BuyDisplay = { ItemDisplay = { GetItemKey = function() return SIM.open and { itemID = SIM.open } end } }
ah.CommoditiesBuyFrame.ItemList = { RefreshFrame = { RefreshButton = NewFrame("Button") } }
ah.ItemBuyFrame = NewFrame("Frame"); ah.ItemBuyFrame._shown = false
ah.CommoditiesSellFrame = NewFrame("Frame"); ah.CommoditiesSellFrame._shown = false
ah.ItemSellFrame = NewFrame("Frame"); ah.ItemSellFrame._shown = false

local function SearchAnswer(item)
  return function() FIRE("COMMODITY_SEARCH_RESULTS_UPDATED", item) end
end

ah.SearchBar.FavoritesSearchButton._onclick = function()
  Send("FavoritesSearch", {}, function() FIRE("AUCTION_HOUSE_BROWSE_RESULTS_UPDATED") end)
end
ah.CommoditiesBuyFrame.ItemList.RefreshFrame.RefreshButton._onclick = function()
  if SIM.refresh_off then return end -- a disabled button: the click sends nothing
  Send("Refresh", { SIM.open }, SearchAnswer(SIM.open))
end
ah.CommoditiesBuyFrame.ItemList.RefreshFrame.RefreshButton.IsEnabled = function() return not SIM.refresh_off end
function ah:SetDisplayMode()
  self.CommoditiesBuyFrame:Hide(); self.CommoditiesSellFrame:Hide()
  self.BrowseResultsFrame._shown = false
  self.BrowseResultsFrame:Show()
end
function ah:SelectBrowseResult(r)
  SIM.open = r.itemKey.itemID
  self.BrowseResultsFrame:Hide()
  Send("SelectBrowseResult", { SIM.open }, SearchAnswer(SIM.open))
  self.CommoditiesBuyFrame:Show()
end
function OPEN_SELL_TAB()
  ah.CommoditiesBuyFrame:Hide(); ah.BrowseResultsFrame:Hide()
  ah.CommoditiesSellFrame:Show()
end

C_AuctionHouse = {
  IsThrottledMessageSystemReady = function() return SIM.ready end,
  MakeItemKey = function(id) return { itemID = id } end,
  SendSearchQuery = function(key) Send("SendSearchQuery", { key.itemID }, SearchAnswer(key.itemID)) end,
  GetNumCommoditySearchResults = function(item) return #(SIM.books[item] or {}) end,
  HasFullCommoditySearchResults = function() return true end,
  GetCommoditySearchResultsQuantity = function(item)
    local n = 0
    for _, t in ipairs(SIM.books[item] or {}) do n = n + t.qty end
    return n
  end,
  GetCommoditySearchResultInfo = function(item, i)
    local t = (SIM.books[item] or {})[i]
    return t and { unitPrice = t.price, quantity = t.qty, numOwnerItems = t.mine or 0 }
  end,
  GetBrowseResults = function()
    local out = {}
    for _, id in ipairs(SIM.favorites) do
      local b = SIM.books[id] or {}
      local total = 0
      for _, t in ipairs(b) do total = total + t.qty end
      out[#out + 1] = { itemKey = { itemID = id }, minPrice = b[1] and b[1].price or 0, totalQuantity = total }
    end
    return out
  end,
  IsFavoriteItem = function() return true end,
  QueryOwnedAuctions = function()
    Send("QueryOwnedAuctions", {}, function() SIM.owned_answered = NOW; FIRE("OWNED_AUCTIONS_UPDATED") end)
  end,
  GetNumOwnedAuctions = function() return #SIM.owned end,
  GetOwnedAuctionInfo = function(i) return SIM.owned[i] end,
  StartCommoditiesPurchase = function(item, qty)
    Send("StartCommoditiesPurchase", { item, qty }, function()
      local total = BookTotal(item, qty)
      if not total then FIRE("COMMODITY_PRICE_UNAVAILABLE") return end
      total = total + SIM.move_quote
      SIM.quote = { item = item, qty = qty, total = total, at = NOW }
      FIRE("COMMODITY_PRICE_UPDATED", math.floor(total / qty), total)
    end)
  end,
  ConfirmCommoditiesPurchase = function(item, qty)
    Send("ConfirmCommoditiesPurchase", { item, qty, SIM.quote and SIM.quote.total }, function()
      SIM.confirming = nil
      if SIM.fail_confirm or Rand() > SIM.win_chance or not BookTotal(item, qty) then
        if SIM.busy_after_buy then SIM.ready = false; After(SIM.busy_after_buy, function() SIM.ready = true end) end
        if SIM.button_off_after_fail then
          SIM.refresh_off = true
          After(SIM.button_off_after_fail, function() SIM.refresh_off = false end)
        end
        FIRE("COMMODITY_PURCHASE_FAILED")
      else
        Take(item, qty)
        MONEY = MONEY - (SIM.quote and SIM.quote.total or 0)
        GIVE(item, qty)
        if SIM.busy_after_buy then SIM.ready = false; After(SIM.busy_after_buy, function() SIM.ready = true end) end
        -- SIM.purchased: also send COMMODITY_PURCHASED (first) with this many units, or true for all
        if SIM.purchased then FIRE("COMMODITY_PURCHASED", item, SIM.purchased == true and qty or SIM.purchased) end
        if not SIM.no_succeeded then FIRE("COMMODITY_PURCHASE_SUCCEEDED") end
        FIRE("BAG_UPDATE_DELAYED")
      end
    end)
    SIM.confirming = { item = item, qty = qty } -- after Send, so the call itself isn't counted as waiting on itself
  end,
  CancelCommoditiesPurchase = function() Note("CancelCommoditiesPurchase", {}) SIM.quote = nil end,
  -- SIM.quote_secs: how long the server holds a quote (nil: this client doesn't say)
  GetQuoteDurationRemaining = function()
    if SIM.quote_secs == nil then return nil end
    if not (SIM.quote and SIM.quote.at) then return 0 end
    return math.max(0, SIM.quote_secs - (NOW - SIM.quote.at))
  end,
  CancelSell = function() Note("CancelSell", {}) end,
  -- Full-market scan. SIM.replicate: { {item, count, buyout}, ... }; read 0-based like the client.
  ReplicateItems = function()
    Send("ReplicateItems", {}, function() SIM.replicated = true FIRE("REPLICATE_ITEM_LIST_UPDATE") end)
  end,
  GetNumReplicateItems = function() return SIM.replicated and #(SIM.replicate or {}) or 0 end,
  GetReplicateItemInfo = function(i)
    local r = SIM.replicated and SIM.replicate[i + 1]
    if not r then return nil end
    return "name", 1, r[2], 1, true, 1, nil, 0, 0, r[3], 0, nil, nil, "Seller", "Seller", 0, r[1], true
  end,
  -- Like the real client: counts the item across all bags, not just this slot.
  GetAvailablePostCount = function(loc)
    local s = SIM.bags[loc.bag] and SIM.bags[loc.bag][loc.slot]
    return s and COUNT(s.itemID) or 0
  end,
  CalculateCommodityDeposit = function(_, _, qty) return 3 * qty end,
  PostCommodity = function(loc, duration, qty, price)
    local s = SIM.bags[loc.bag] and SIM.bags[loc.bag][loc.slot]
    if SIM.post_needs_confirm then
      Note("PostCommodity", { s and s.itemID, qty, price, loc.bag, loc.slot, duration })
      return true
    end
    local posting = { item = s and s.itemID, qty = qty, price = price, bag = loc.bag, slot = loc.slot }
    Send("PostCommodity", { s and s.itemID, qty, price, loc.bag, loc.slot, duration }, function()
      local p = posting
      SIM.posting = nil
      if s then
        TAKE(p.item, qty)
        table.insert(SIM.books[p.item], 1, { price = p.price, qty = qty, mine = qty })
        table.sort(SIM.books[p.item], function(a, b) return a.price < b.price end)
      end
      FIRE("AUCTION_HOUSE_AUCTION_CREATED")
      FIRE("BAG_UPDATE_DELAYED")
    end)
    SIM.posting = posting
  end,
}

C_Container = {
  GetContainerNumSlots = function(bag) return (bag >= 0 and bag <= 5) and 16 or 0 end,
  GetContainerItemInfo = function(bag, slot)
    local s = SIM.bags[bag] and SIM.bags[bag][slot]
    return s and { itemID = s.itemID, stackCount = s.stackCount }
  end,
}
C_Item = {
  GetItemNameByID = function(id) return SIM.names[id] end,
  GetItemInfoInstant = function(name)
    for id, n in pairs(SIM.names) do if n == name then return id end end
  end,
}

-- Mail: inbox rows { kind = "seller"|"expired", name, qty, bid, deposit, consignment, days, item }
GetInboxNumItems = function() return #SIM.inbox end
GetInboxInvoiceInfo = function(i)
  local m = SIM.inbox[i]
  if m.kind == "seller" then
    return "seller", m.name, "Buyer", m.bid, nil, m.deposit, m.consignment, nil, nil, nil, m.qty
  end
  return nil
end
GetInboxHeaderInfo = function(i)
  local m = SIM.inbox[i]
  local subject = m.kind == "expired" and ("Auction expired: " .. m.name) or ("Auction successful: " .. m.name)
  return nil, nil, "Auction House", subject, 0, 0, m.days
end
GetInboxItem = function(i)
  local m = SIM.inbox[i]
  -- no_count: the client gave no count (item info not loaded yet)
  return m.name, m.item, nil, (not m.no_count) and m.qty or nil
end

function OPEN_AH()
  ah._shown = true
  ah.BrowseResultsFrame._shown = true
  ah.CommoditiesBuyFrame._shown = false
  FIRE("AUCTION_HOUSE_SHOW")
end
function CLOSE_AH()
  ah._shown = false
  FIRE("AUCTION_HOUSE_CLOSED")
end
function PRESS(key)
  SIM.pressing = true
  local ok, err = pcall(wb_Trader_Press, key)
  SIM.pressing = false
  if not ok then error(err) end
end
