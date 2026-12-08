-- wb_Trader window, chat lines and slash command. Reads the shell's state; never
-- trades. Kept small on purpose: whether what's on screen qualifies, the open item, this visit.

local _, ns = ...
local Core = ns.Core
local S = ns.Shell

-- Coins with the game's own gold, silver and copper icons, built from the textures
-- directly (this client has no GetCoinTextureString). Zero parts are left out.
local ICON = "|TInterface\\MoneyFrame\\UI-%sIcon:0:0:2:0|t"
local GOLD, SILVER, COPPER = ICON:format("Gold"), ICON:format("Silver"), ICON:format("Copper")
local function Coins(c)
  if not c then return "-" end
  c = math.floor(math.abs(c) + 0.5)
  local g, si, cp = math.floor(c / 10000), math.floor(c / 100) % 100, c % 100
  local out = {}
  if g > 0 then out[#out + 1] = g .. GOLD end
  if si > 0 then out[#out + 1] = si .. SILVER end
  if cp > 0 or #out == 0 then out[#out + 1] = cp .. COPPER end
  return table.concat(out, " ")
end
local function SignedCoins(c)
  if not c or c == 0 then return "|cffaaaaaa0|r" end
  return (c < 0 and "|cffff5555-" or "|cff55ff55+") .. Coins(c) .. "|r"
end

local function Name(item) return (wb_TraderNames and wb_TraderNames[item]) or ("item " .. tostring(item)) end

-- Chat ----------------------------------------------------------------------------

function wb_Trader_Chat(c)
  local f = DEFAULT_CHAT_FRAME
  if not (f and c) then return end
  local line
  if c.kind == "bought" then
    line = "|cffffd100Bought|r " .. c.qty .. " " .. Name(c.item) .. "  " .. SignedCoins(c.profit)
      .. "  |cffaaaaaasession|r " .. SignedCoins(c.session_total)
  elseif c.kind == "posted" then
    line = "|cff66ccffPosted|r " .. c.qty .. " " .. Name(c.item) .. " at " .. Coins(c.price) .. "  " .. SignedCoins(c.profit)
  elseif c.kind == "failed" then
    line = "|cffff7777Missed|r " .. Name(c.item) .. "  |cff888888" .. tostring(c.reason or "") .. "|r"
  elseif c.kind == "held" then
    -- A deliberate hold, so it isn't sold by hand at a loss.
    local n = (c.qty and (c.qty .. " ") or "") .. Name(c.item)
    if c.why == "under" then
      line = "|cffffd100Holding|r " .. n .. ": best price " .. Coins(c.price) .. " is under your floor "
        .. Coins(c.floor) .. (c.cost and (" (paid " .. Coins(math.floor(c.cost + 0.5)) .. " each)") or "")
        .. ". |cffaaaaaaSelling now loses money; it stays in your bags on purpose.|r"
    elseif c.why == "noprice" then
      line = "|cffffd100Holding|r " .. n .. ": no price to go by yet. |cffaaaaaaIt stays in your bags on purpose.|r"
    else
      line = "|cffffd100Holding|r " .. n .. ": no stack the AH can post from right now."
    end
  else
    line = tostring(c.kind) .. " " .. Name(c.item)
  end
  f:AddMessage(line)
end

-- Window ---------------------------------------------------------------------------
-- Three parts: a status band that says whether what's on screen qualifies (not what the
-- next press does: with steady pressing that's nearly always "waiting"), the open item
-- with its max in coins, and this visit's results.

-- Stock looks only: white for what's live, gray for what isn't, red only for a real block.
-- Session profit in the window is plain white (red if negative), like the game's own money.
local function PlainCoins(c)
  if not c or c == 0 then return "0" end
  return c < 0 and ("|cffff5555-" .. Coins(c) .. "|r") or Coins(c)
end

local W
local function Text(parent, font, justify)
  local f = parent:CreateFontString(nil, "OVERLAY", font)
  f:SetJustifyH(justify or "LEFT")
  return f
end

-- The Legacy Challenges card art (found with /trader probe). Each piece takes the first
-- name this client has; with none, the window keeps its plain backdrop.
local function Atlas(names)
  if not (C_Texture and C_Texture.GetAtlasInfo) then return nil end
  for _, name in ipairs(names) do
    local ok, info = pcall(C_Texture.GetAtlasInfo, name)
    if ok and info then return name, info end
  end
end
-- The status band wears a challenge card in one of three looks (names from /trader probe):
--   off       nothing to buy: the gray "-Disable" card
--   selected  bait: the gray card with the gold "selected" border
--   done      a real buy: the completed card, warm with its blue ribbon
local ART = {
  off = { "Legacy-Challenge-Cards-Disable" },
  offRibbon = { "Legacy-Challenge-Cards-Ribbon-Blue-Disable" },
  selected = { "Legacy-Challenge-Cards-selected" },
  done = { "Legacy-Challenge-Cards" },
  doneRibbon = { "Legacy-Challenge-Cards-Ribbon-Blue" },
}
local CARD_W, CARD_H, RIBBON_W, RIBBON_H, RIBBON_Y = 552, 121, 466, 46, 12

local function Piece(parent, layer, names)
  local name, info = Atlas(names)
  if not name then return nil end
  local t = parent:CreateTexture(nil, layer)
  t:SetAtlas(name, false)
  t.info = info
  return t
end

local function Build()
  if W then return W end
  -- Blizzard's standard window (the AH's and Legacy Challenges' frame), without the
  -- round portrait. Falls back to a plain dark box if this client lacks the template.
  for _, tpl in ipairs({ "ButtonFrameTemplate", "PortraitFrameTemplate" }) do
    local ok, f = pcall(CreateFrame, "Frame", "wb_TraderWindow", UIParent, tpl)
    if ok and f and (f.TitleContainer or f.TitleText or f.NineSlice) then
      W = f
      break
    end
  end
  if W then
    W.framed = true
    pcall(function()
      if ButtonFrameTemplate_HidePortrait then ButtonFrameTemplate_HidePortrait(W) end
      if ButtonFrameTemplate_HideButtonBar then ButtonFrameTemplate_HideButtonBar(W) end
    end)
    local portrait = W.PortraitContainer or W.portrait or W.Portrait
    if portrait and portrait.Hide then portrait:Hide() end
    if W.Inset then
      W.Inset:ClearAllPoints()
      W.Inset:SetPoint("TOPLEFT", 4, -24)
      W.Inset:SetPoint("BOTTOMRIGHT", -6, 4)
    end
  else
    W = CreateFrame("Frame", "wb_TraderWindow", UIParent, "BackdropTemplate")
    if W.SetBackdrop then
      W:SetBackdrop({ bgFile = "Interface\\DialogFrame\\UI-DialogBox-Background-Dark", edgeFile = "Interface\\Tooltips\\UI-Tooltip-Border",
        edgeSize = 12, insets = { left = 3, right = 3, top = 3, bottom = 3 } })
      W:SetBackdropColor(0, 0, 0, 0.85)
    end
  end
  W:SetSize(270, 200)
  W:SetFrameStrata("HIGH")
  W:SetMovable(true)
  W:EnableMouse(true)
  W:RegisterForDrag("LeftButton")
  W:SetScript("OnDragStart", W.StartMoving)
  W:SetScript("OnDragStop", W.StopMovingOrSizing)

  if W.framed then
    W.title = (W.TitleContainer and W.TitleContainer.TitleText) or W.TitleText
    if not W.title then
      W.title = Text(W, "GameFontNormal", "CENTER")
      W.title:SetPoint("TOP", 0, -5)
    end
    W.plan = Text(W, "GameFontDisableSmall", "RIGHT")
  else
    W.title = Text(W, "GameFontNormal")
    W.title:SetPoint("TOPLEFT", 10, -8)
    W.plan = Text(W, "GameFontDisableSmall", "RIGHT")
  end
  -- Padding like the Legacy Challenges window: the card sits 12 in from the inset's
  -- edges, and its text 18 in from the card's.
  if W.framed then
    W.padL, W.padR, W.top = 16, 18, 36
  else
    W.padL, W.padR, W.top = 10, 10, 28
  end

  -- Status band
  W.band = CreateFrame("Frame", nil, W, "BackdropTemplate")
  W.band:SetPoint("TOPLEFT", W.padL, -W.top)
  W.band:SetPoint("TOPRIGHT", -W.padR, -W.top)
  W.band:SetHeight(46)
  W.card = Piece(W.band, "BACKGROUND", ART.off)
  if W.card then
    W.card:SetAllPoints()
    W.cardDone = Piece(W.band, "BACKGROUND", ART.done)
    W.ribbon = Piece(W.band, "BORDER", ART.offRibbon)
    W.ribbonDone = Piece(W.band, "BORDER", ART.doneRibbon)
    W.cardSelected = Piece(W.band, "ARTWORK", ART.selected)
    if W.cardDone then W.cardDone:SetAllPoints() end
    if W.cardSelected then W.cardSelected:SetAllPoints() end
    for _, t in ipairs({ W.cardDone, W.ribbonDone, W.cardSelected }) do t:Hide() end
  elseif W.band.SetBackdrop then
    W.band:SetBackdrop({ bgFile = "Interface\\Buttons\\WHITE8X8", edgeFile = "Interface\\Buttons\\WHITE8X8", edgeSize = 1 })
    W.band:SetBackdropColor(0, 0, 0, 0.3)
  end
  W.state = Text(W.band, "GameFontHighlightLarge")
  W.state:SetPoint("RIGHT", -18, 0)
  W.detail = Text(W.band, "GameFontHighlightSmall")
  W.detail:SetPoint("TOPLEFT", W.state, "BOTTOMLEFT", 0, -6)
  W.detail:SetPoint("RIGHT", -18, 0)

  -- The open item
  W.item = Text(W, "GameFontNormalLarge")
  W.item:SetPoint("TOPLEFT", W.band, "BOTTOMLEFT", 4, -14)
  W.item:SetPoint("RIGHT", -W.padR, 0)
  W.maxLabel = Text(W, "GameFontDisableSmall")
  W.maxLabel:SetPoint("TOPLEFT", W.item, "BOTTOMLEFT", 0, -8)
  W.maxLabel:SetText("MAX")
  W.max = Text(W, "GameFontHighlightLarge")
  W.max:SetPoint("LEFT", W.maxLabel, "RIGHT", 8, 0)
  W.cheapLabel = Text(W, "GameFontDisableSmall")
  W.cheapLabel:SetPoint("TOPLEFT", W.maxLabel, "BOTTOMLEFT", 0, -10)
  W.cheapLabel:SetText("LOW")
  W.cheap = Text(W, "GameFontHighlight")
  W.cheap:SetPoint("LEFT", W.cheapLabel, "RIGHT", 8, 0)

  -- This visit
  W.rule = W:CreateTexture(nil, "ARTWORK")
  W.rule:SetHeight(1)
  W.rule:SetColorTexture(1, 1, 1, 0.12)
  W.session = Text(W, "GameFontHighlight")
  W.stats = Text(W, "GameFontDisableSmall")

  -- Stock: everything bought and not yet sold, with quantity and average cost. An item
  -- leaves the list when it's sold. Click the heading to fold it.
  W.stockBtn = CreateFrame("Button", nil, W)
  W.stockBtn:SetSize(160, 14)
  W.stockHead = Text(W.stockBtn, "GameFontNormalSmall")
  W.stockHead:SetPoint("LEFT", 0, 0)
  W.stockBtn:SetScript("OnClick", function()
    wb_TraderSettings.stock = wb_TraderSettings.stock == false
    wb_Trader_Render()
  end)
  W.stockQtyHead = Text(W, "GameFontDisableSmall", "RIGHT")
  W.stockQtyHead:SetText("Qty")
  W.stockAvgHead = Text(W, "GameFontDisableSmall", "RIGHT")
  W.stockAvgHead:SetText("Avg")
  W.stockRows = {}

  -- Details: the agent loop's status and the running experiment. Click to fold.
  W.detailsBtn = CreateFrame("Button", nil, W)
  W.detailsBtn:SetSize(120, 14)
  W.detailsHead = Text(W.detailsBtn, "GameFontNormalSmall")
  W.detailsHead:SetPoint("LEFT", 0, 0)
  W.detailsBtn:SetScript("OnClick", function()
    wb_TraderSettings.details = wb_TraderSettings.details == false
    wb_Trader_Render()
  end)
  W.loopLine = Text(W, "GameFontDisableSmall")
  W.testLine = Text(W, "GameFontDisableSmall")
  W.nowLine = Text(W, "GameFontHighlightSmall")

  W:Hide()
  return W
end

local function PlanAge(st)
  local p = st.plan
  if not p.built then return "|cffff5555no plan|r" end
  local h = math.floor((time() - p.built) / 3600)
  local text = h < 1 and "plan fresh" or ("plan " .. h .. "h old")
  return Core.PlanStale(st) and ("|cffff5555" .. text .. "|r") or text
end

-- look: "off", "selected" (bait) or "done" (a real buy)
local function Band(w, look, state, detail)
  w.state:SetText(state or "")
  w.detail:SetText(detail or "")
  local live = look ~= "off"
  w.state:SetTextColor(live and 1 or 0.55, live and 1 or 0.55, live and 1 or 0.55)
  w.detail:SetTextColor(live and 0.9 or 0.5, live and 0.9 or 0.5, live and 0.9 or 0.5)
  if w.card then
    local done = look == "done" and w.cardDone ~= nil
    w.card:SetShown(not done)
    if w.cardDone then w.cardDone:SetShown(done) end
    if w.ribbon then w.ribbon:SetShown(not (done and w.ribbonDone)) end
    if w.ribbonDone then w.ribbonDone:SetShown(done) end
    if w.cardSelected then w.cardSelected:SetShown(look == "selected") end
  elseif w.band.SetBackdropBorderColor then
    local g = live and 0.8 or 0.35
    w.band:SetBackdropBorderColor(g, g * 0.85, g * 0.5, 0.9)
  end
end

local STOCK_ROWS, STOCK_QTY_W, STOCK_AVG_W = 12, 50, 90 -- rows shown, column widths

local lastSell -- the last selling line that wasn't just "waiting"

local function Ago(t)
  local m = math.max(0, math.floor((time() - t) / 60))
  if m < 60 then return m .. "m ago" end
  if m < 48 * 60 then return math.floor(m / 60) .. "h ago" end
  return math.floor(m / 1440) .. "d ago"
end

local function Short(s, n)
  s = tostring(s or "")
  return #s > n and (s:sub(1, n - 2) .. "..") or s
end

-- Three short lines: what the loop last said, the experiment and its leader, and the
-- arm the next buy on this page will use.
local function DetailLines(st, deal)
  local loop = st.plan.loop
  local e = loop and loop.exp
  local a = "|cffffd100Loop|r  " .. Short(loop and loop.status or "no status yet", 34)
  if loop and loop.status and loop.status_at then a = a .. ", " .. Ago(loop.status_at) end
  local b = "|cffffd100Test|r  none running"
  if e then
    local names = {}
    for _, x in ipairs(e.arms or {}) do names[#names + 1] = x.name end
    local state = e.leader and (e.leader .. (e.decided and " won" or " leads")) or table.concat(names, " / ")
    b = "|cffffd100Test|r  " .. Short(e.name, 22) .. ": " .. state
  end
  local c
  local arm = deal and deal.view == "commodity" and Core.Arm(st, deal.item, "buy")
  if arm then c = "|cffffd100Now|r   " .. arm.name .. " on this item" end
  return a, b, c
end

function wb_Trader_Render()
  local w = W
  local st = S.st
  if not (w and w:IsShown() and st) then return end
  local d = S.disp or {}
  w.title:SetText("wb_Trader")
  w.plan:SetText(PlanAge(st))

  local deal = Core.Deal(st)
  if st.view == "sell" or not deal then
    if d.tone ~= "wait" then lastSell = d end
    local ld = lastSell or d
    Band(w, ld.tone == "go" and "done" or "off", ld.next or "", ld.why or "")
  elseif deal.view == "favorites" then
    if deal.state == "deal" then
      Band(w, "done", "Deal: " .. Name(deal.item), deal.under .. "% under max at " .. Coins(deal.price))
    else
      Band(w, "off", "No deals in favorites", "Refreshing")
    end
  elseif deal.state == "deal" then
    Band(w, "done", "Buy", deal.units .. " under max")
  elseif deal.state == "checking" then
    Band(w, "off", "Checking", deal.units .. " under max on an older list")
  elseif deal.state == "bait" then
    Band(w, "selected", "Bait", deal.units .. " under max, need " .. deal.min_qty)
  elseif deal.state == "none" then
    Band(w, "off", "Nothing under max", "Watching for new listings")
  elseif deal.state == "off" then
    Band(w, "off", "Not in the plan", "Going back to favorites")
  else
    Band(w, "off", "Loading", "")
  end
  -- A real block (can't afford, holding enough, price moved) shows under the band.
  if d.tone == "stop" and d.why and d.why ~= "" and st.view ~= "sell" then w.detail:SetText("|cffff7777" .. d.why .. "|r") end

  local showItem = deal and deal.view == "commodity"
  for _, f in ipairs({ w.item, w.maxLabel, w.max, w.cheapLabel, w.cheap }) do f:SetShown(showItem and true or false) end
  -- Selling: items held on purpose this visit stay listed, so they aren't sold by hand.
  local held = st.view == "sell" and st.selling and st.selling.held
  local heldText
  if held and not showItem then
    local names = {}
    for item, h in pairs(held) do names[#names + 1] = Name(item) .. (h.count and (" (" .. h.count .. ")") or "") end
    table.sort(names)
    if #names > 0 then heldText = "|cffffd100Holding|r " .. table.concat(names, ", ") end
  end
  if heldText then w.item:SetText(heldText); w.item:SetShown(true) end
  if showItem then
    w.item:SetText(Name(deal.item))
    w.max:SetText(deal.max and Coins(deal.max) or "|cffff7777none|r")
    w.cheap:SetText(deal.cheapest and Coins(deal.cheapest) or "-")
  end


  -- The whole session, every item: profit first, then wins and units. Per-buy profit is in chat.
  local wins, tries, units = 0, 0, 0
  for _, x in pairs(st.session) do wins, tries, units = wins + x.wins, tries + x.tries, units + x.units end
  w.session:SetText("Session   " .. PlainCoins(st.session_profit))
  w.stats:SetText(tries > 0 and ("won |cffffd100%d|r of %d   %d units"):format(wins, tries, units) or "")

  -- Stock list: most gold tied up first. Red when the seller would hold it (selling now
  -- would be under your floor), so it isn't sold by hand at a loss.
  local stock = {}
  for item, c in pairs(st.costs or {}) do
    -- Flips only: items you've sniped, not things bought by hand for playing.
    if c.units and c.units > 0 and st.flips and st.flips[item] then
      -- Once your auctions are known this visit: what's really there (bags + still
      -- listed). Before that, the purchase records' count.
      local qty = c.units
      if st.owned then qty = ((st.bags[item] and st.bags[item].count) or 0) + (st.owned[item] or 0) end
      -- Average of your newest buys covering what you hold, not every buy ever.
      local avg = Core.RecentAvg(st.lots, item, qty) or c.total / c.units
      if qty > 0 then stock[#stock + 1] = { item = item, units = qty, total = qty * avg, avg = avg } end
    end
  end
  table.sort(stock, function(a, b) if a.total ~= b.total then return a.total > b.total end return a.item < b.item end)
  local stockOpen = wb_TraderSettings.stock ~= false
  w.stockHead:SetText((stockOpen and "[-]" or "[+]") .. " Bought, not sold (" .. #stock .. ")")
  w.stockBtn:SetShown(#stock > 0)
  local shown = stockOpen and math.min(#stock, STOCK_ROWS) or 0
  for k = 1, math.max(shown, #w.stockRows) do
    local row = w.stockRows[k]
    if k <= shown then
      if not row then
        row = { name = Text(w, "GameFontHighlightSmall"), qty = Text(w, "GameFontHighlightSmall", "RIGHT"),
          avg = Text(w, "GameFontHighlightSmall", "RIGHT") }
        w.stockRows[k] = row
      end
      local e = stock[k]
      local avg = e.avg
      local L = st.listings[e.item]
      local price = L and L.tiers and Core.SellPrice(st, e.item, L.tiers)
      local floor = Core.Floor(st, e.item)
      local red = price and floor and price < floor
      row.name:SetText((red and "|cffff7777" or "") .. Name(e.item) .. (red and "|r" or ""))
      row.qty:SetText(tostring(e.units))
      row.avg:SetText(Coins(math.floor(avg + 0.5)))
    end
    if row then for _, f in pairs(row) do f:SetShown(k <= shown) end end
  end
  w.stockMore = w.stockMore or Text(w, "GameFontDisableSmall")
  w.stockMore:SetText(#stock > shown and stockOpen and ("+" .. (#stock - shown) .. " more") or "")
  w.stockMore:SetShown(stockOpen and #stock > shown)
  w.stockQtyHead:SetShown(shown > 0)
  w.stockAvgHead:SetShown(shown > 0)

  local open = wb_TraderSettings.details ~= false
  w.detailsHead:SetText((open and "[-]" or "[+]") .. " Details")
  local la, lb, lc = DetailLines(st, deal)
  local lines = { { w.loopLine, la }, { w.testLine, lb }, { w.nowLine, lc } }
  for _, l in ipairs(lines) do
    l[1]:SetText(l[2] or "")
    l[1]:SetShown(open and l[2] ~= nil)
  end

  -- Width: fit the longest line, so nothing pokes out as numbers grow.
  local widest = 0
  for _, f in ipairs({ w.state, w.detail, w.item, w.session, w.stats, w.loopLine, w.testLine, w.nowLine }) do
    if f:IsShown() and f.GetStringWidth then widest = math.max(widest, (f:GetStringWidth() or 0) + ((f == w.state or f == w.detail) and 36 or 0)) end
  end
  for _, row in ipairs(w.stockRows) do
    if row.name:IsShown() and row.name.GetStringWidth then
      widest = math.max(widest, (row.name:GetStringWidth() or 0) + 8 + STOCK_QTY_W + STOCK_AVG_W)
    end
  end
  for _, pair in ipairs({ { w.maxLabel, w.max }, { w.cheapLabel, w.cheap } }) do
    if pair[2]:IsShown() and pair[2].GetStringWidth then
      widest = math.max(widest, (pair[1]:GetStringWidth() or 0) + 8 + (pair[2]:GetStringWidth() or 0))
    end
  end
  w:SetWidth(math.max(290, math.ceil(widest) + w.padL + w.padR + 8))

  -- The band keeps the card's own shape (552 x 121); its text sits 18 in, centered.
  local bw = (w:GetWidth() or 290) - w.padL - w.padR
  local bh = w.card and math.max(52, math.floor(bw * CARD_H / CARD_W + 0.5)) or 52
  w.band:SetHeight(bh)
  local k = bw / CARD_W
  for _, r in ipairs({ w.ribbon or false, w.ribbonDone or false }) do
    if r then
      r:ClearAllPoints()
      r:SetPoint("TOPLEFT", w.band, "TOPLEFT", 0, -math.floor(RIBBON_Y * k + 0.5))
      r:SetSize(RIBBON_W * k, RIBBON_H * k)
    end
  end
  local textH = (w.detail:GetText() or "") ~= "" and 36 or 18
  w.state:ClearAllPoints()
  w.state:SetPoint("TOPLEFT", w.band, "TOPLEFT", 18, -math.max(10, math.floor((bh - textH) / 2)))
  w.state:SetPoint("RIGHT", w.band, "RIGHT", -18, 0)

  -- Below the band, laid out top to bottom with fixed gaps so the height is exact.
  local y = w.top + bh -- from the window's top
  if showItem then y = y + 14 + 16 + 8 + 14 + 10 + 12 elseif heldText then y = y + 14 + 16 end
  w.rule:ClearAllPoints()
  w.rule:SetPoint("TOPLEFT", w, "TOPLEFT", w.padL + 4, -(y + 14))
  w.rule:SetPoint("RIGHT", w, "RIGHT", -w.padR - 4, 0)
  w.session:ClearAllPoints()
  w.session:SetPoint("TOPLEFT", w.rule, "BOTTOMLEFT", 0, -10)
  w.plan:ClearAllPoints()
  w.plan:SetPoint("RIGHT", w.rule, "RIGHT", 0, 0)
  w.plan:SetPoint("TOP", w.session, "TOP", 0, -1)
  w.stats:ClearAllPoints()
  w.stats:SetPoint("TOPLEFT", w.session, "BOTTOMLEFT", 0, -5)
  y = y + 14 + 1 + 10 + 14 + (tries > 0 and 5 + 12 or 0)
  y = y + 10
  if w.stockBtn:IsShown() then
    w.stockBtn:ClearAllPoints()
    w.stockBtn:SetPoint("TOPLEFT", w, "TOPLEFT", w.padL + 4, -y)
    local right = -w.padR - 4
    w.stockAvgHead:ClearAllPoints()
    w.stockAvgHead:SetPoint("TOPRIGHT", w, "TOPRIGHT", right, -(y + 1))
    w.stockQtyHead:ClearAllPoints()
    w.stockQtyHead:SetPoint("TOPRIGHT", w, "TOPRIGHT", right - STOCK_AVG_W, -(y + 1))
    y = y + 14
    for _, row in ipairs(w.stockRows) do
      if row.name:IsShown() then
        row.name:ClearAllPoints(); row.qty:ClearAllPoints(); row.avg:ClearAllPoints()
        row.name:SetPoint("TOPLEFT", w, "TOPLEFT", w.padL + 8, -(y + 3))
        row.name:SetPoint("RIGHT", w, "RIGHT", right - STOCK_AVG_W - STOCK_QTY_W, 0)
        row.qty:SetPoint("TOPRIGHT", w, "TOPRIGHT", right - STOCK_AVG_W, -(y + 3))
        row.avg:SetPoint("TOPRIGHT", w, "TOPRIGHT", right, -(y + 3))
        y = y + 3 + 12
      end
    end
    if w.stockMore:IsShown() then
      w.stockMore:ClearAllPoints()
      w.stockMore:SetPoint("TOPLEFT", w, "TOPLEFT", w.padL + 8, -(y + 3))
      y = y + 3 + 12
    end
    y = y + 10
  end
  w.detailsBtn:ClearAllPoints()
  w.detailsBtn:SetPoint("TOPLEFT", w, "TOPLEFT", w.padL + 4, -y)
  y = y + 14
  for _, l in ipairs(lines) do
    if l[1]:IsShown() then
      l[1]:ClearAllPoints()
      l[1]:SetPoint("TOPLEFT", w, "TOPLEFT", w.padL + 4, -(y + 4))
      y = y + 4 + 12
    end
  end
  w:SetHeight(y + (w.framed and 18 or 12))
end

-- With wb_AHSnipe also loaded, its window sits in the same spot: wb_Trader's
-- stays hidden until one of its keys is pressed this session.
local used = false
function wb_Trader_Used()
  if not used then used = true wb_Trader_ShowWindow(true) end
end

local function OldAddonLoaded()
  local f = (C_AddOns and C_AddOns.IsAddOnLoaded) or IsAddOnLoaded
  if not f then return false end
  local ok, loaded = pcall(f, "wb_AHSnipe")
  return ok and loaded and true or false
end

function wb_Trader_ShowWindow(show)
  local w = Build()
  if show and OldAddonLoaded() and not used then show = false end
  if show and wb_TraderSettings.window ~= false then
    if not w.placed and AuctionHouseFrame then
      w:ClearAllPoints()
      w:SetPoint("TOPLEFT", AuctionHouseFrame, "TOPRIGHT", 4, 0)
      w.placed = true
    end
    w:Show()
    wb_Trader_Render()
  else
    w:Hide()
  end
end

-- Probe: list the textures of the frame under the mouse (and its parents), so the window
-- can borrow the game's own art. Saved in wb_TraderSettings.probe for reading after /reload.
function wb_Trader_Probe()
  local focus
  if GetMouseFoci then focus = (GetMouseFoci() or {})[1] elseif GetMouseFocus then focus = GetMouseFocus() end
  if not focus then print("Trader probe: nothing under the mouse.") return end
  local lines, seen = {}, {}
  local function add(text) if not seen[text] then seen[text] = true lines[#lines + 1] = text end end
  local function regions(frame, depth)
    local name = (frame.GetName and frame:GetName()) or (frame.GetDebugName and frame:GetDebugName()) or "?"
    add(("%sframe %s (%s) %dx%d"):format(string.rep("  ", depth), tostring(name), tostring((frame:GetObjectType())),
      math.floor(frame:GetWidth() or 0), math.floor(frame:GetHeight() or 0)))
    if frame.GetBackdrop then
      local ok, b = pcall(frame.GetBackdrop, frame)
      if ok and b then add(("%s  backdrop bg=%s edge=%s"):format(string.rep("  ", depth), tostring(b.bgFile), tostring(b.edgeFile))) end
    end
    for _, r in ipairs({ frame:GetRegions() }) do
      if r.GetObjectType and r:GetObjectType() == "Texture" then
        local atlas = r.GetAtlas and r:GetAtlas()
        local file = r.GetTexture and r:GetTexture()
        local l, t, rr, b = 0, 0, 1, 1
        if r.GetTexCoord then
          local c = { r:GetTexCoord() }
          l, t, rr, b = c[1], c[2], c[7], c[8]
        end
        add(("%s  tex %s layer=%s shown=%s %dx%d coords=%.3f,%.3f,%.3f,%.3f %s"):format(string.rep("  ", depth),
          atlas and ("atlas:" .. atlas) or tostring(file), tostring((r:GetDrawLayer())), tostring((r:IsShown())),
          math.floor(r:GetWidth() or 0), math.floor(r:GetHeight() or 0), l or 0, t or 0, rr or 1, b or 1,
          r.GetVertexColor and select("#", r:GetVertexColor()) >= 3 and ("color=%.2f,%.2f,%.2f"):format(r:GetVertexColor()) or ""))
      end
    end
    if depth < 2 then
      for _, child in ipairs({ frame:GetChildren() }) do regions(child, depth + 1) end
    end
  end
  local f, hops = focus, 0
  while f and hops < 3 do
    regions(f, 0)
    f = f.GetParent and f:GetParent()
    hops = hops + 1
  end
  wb_TraderSettings.probe = lines
  for i = 1, math.min(#lines, 40) do print(lines[i]) end
  print(("Trader probe: %d lines saved. /reload so they reach the saved data."):format(#lines))
end

-- Slash ------------------------------------------------------------------------------

SLASH_WBTRADER1 = "/trader"
SlashCmdList.WBTRADER = function(arg)
  arg = (arg or ""):lower()
  local st = S.st
  if arg == "probe" then
    wb_Trader_Probe()
  elseif arg == "scan" then
    if wb_Trader_Scan then wb_Trader_Scan() end
  elseif arg == "cover" then
    if wb_Trader_Cover then wb_Trader_Cover() end
  elseif arg == "window" then
    wb_TraderSettings.window = wb_TraderSettings.window == false
    wb_Trader_ShowWindow(st and st.ah_open)
    print("Trader window " .. (wb_TraderSettings.window == false and "off" or "on"))
  elseif arg == "ping" then
    wb_TraderSettings.ping = wb_TraderSettings.ping == false
    print("Trader jump ping " .. (wb_TraderSettings.ping == false and "off" or "on"))
  elseif st then
    local p = st.plan
    local n, on = 0, 0
    for _, it in pairs(p.items) do n = n + 1; if it.enabled ~= false then on = on + 1 end end
    print(("Trader: machine %s, plan %s (%s), %d items, %d on. %d facts saved, %d new since the plan.")
      :format(st.machine, tostring(p.plan_id or "none"), PlanAge(st), n, on, #S.log.rows,
        st.counter - ((p.basis and p.basis.synced and p.basis.synced[st.machine]) or 0)))
    print("  /trader window   show or hide the window      /trader ping   jump sound on or off")
    print("  /trader probe    list the textures of the frame under the mouse")
    print("  /trader cover    spreadsheet over the game (the trade key still works)")
    print("  /trader scan     read the whole AH once (every 15 min at most) for the planner's report")
  end
end

BINDING_HEADER_WBTRADER = "wb_Trader"
BINDING_NAME_WBTRADER_MAIN = "Trade (one button: refresh, jump, quote, buy)"
BINDING_NAME_WBTRADER_SELL = "Sell next stack (any AH tab)"
BINDING_NAME_WBTRADER_STAY = "Stay on the open item"
