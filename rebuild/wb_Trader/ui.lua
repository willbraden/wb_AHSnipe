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
  else
    line = tostring(c.kind) .. " " .. Name(c.item)
  end
  f:AddMessage(line)
end

-- Window ---------------------------------------------------------------------------
-- Three parts: a status band that says whether what's on screen qualifies (not what the
-- next press does: with steady pressing that's nearly always "waiting"), the open item
-- with its max in coins, and this visit's results.

local GREEN, YELLOW, GRAY, RED = { 0.25, 0.85, 0.35 }, { 1, 0.82, 0 }, { 0.45, 0.45, 0.45 }, { 1, 0.35, 0.35 }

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
-- A selected challenge card in this client is the "-Disable" card plus the "selected"
-- border (seen with /trader probe). The status band wears it.
local ART = {
  card = { "Legacy-Challenge-Cards-Disable", "Legacy-Challenge-Cards" },
  selected = { "Legacy-Challenge-Cards-selected" },
}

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
  W = CreateFrame("Frame", "wb_TraderWindow", UIParent, "BackdropTemplate")
  W:SetSize(270, 200)
  W:SetFrameStrata("HIGH")
  if W.SetBackdrop then
    W:SetBackdrop({ bgFile = "Interface\\DialogFrame\\UI-DialogBox-Background-Dark", edgeFile = "Interface\\Tooltips\\UI-Tooltip-Border",
      edgeSize = 12, insets = { left = 3, right = 3, top = 3, bottom = 3 } })
    W:SetBackdropColor(0, 0, 0, 0.85)
  end
  W:SetMovable(true)
  W:EnableMouse(true)
  W:RegisterForDrag("LeftButton")
  W:SetScript("OnDragStart", W.StartMoving)
  W:SetScript("OnDragStop", W.StopMovingOrSizing)

  W.title = Text(W, "GameFontNormal")
  W.title:SetPoint("TOPLEFT", 10, -8)
  W.plan = Text(W, "GameFontDisableSmall", "RIGHT")
  W.plan:SetPoint("TOPRIGHT", -10, -10)

  -- Status band
  W.band = CreateFrame("Frame", nil, W, "BackdropTemplate")
  W.band:SetPoint("TOPLEFT", 8, -26)
  W.band:SetPoint("TOPRIGHT", -8, -26)
  W.band:SetHeight(46)
  W.card = Piece(W.band, "BACKGROUND", ART.card)
  if W.card then
    W.card:SetAllPoints()
    W.cardSelected = Piece(W.band, "BORDER", ART.selected)
    if W.cardSelected then
      W.cardSelected:SetAllPoints()
      W.cardSelected:Hide()
    end
  elseif W.band.SetBackdrop then
    W.band:SetBackdrop({ bgFile = "Interface\\Buttons\\WHITE8X8", edgeFile = "Interface\\Buttons\\WHITE8X8", edgeSize = 2 })
  end
  W.state = Text(W.band, "GameFontNormalLarge")
  W.state:SetPoint("TOPLEFT", 14, -9)
  W.state:SetPoint("RIGHT", -10, 0)
  W.detail = Text(W.band, "GameFontHighlightSmall")
  W.detail:SetPoint("TOPLEFT", W.state, "BOTTOMLEFT", 0, -4)
  W.detail:SetPoint("RIGHT", -14, 0)

  -- The open item
  W.item = Text(W, "GameFontNormalLarge")
  W.item:SetPoint("TOPLEFT", W.band, "BOTTOMLEFT", 2, -12)
  W.item:SetPoint("RIGHT", -10, 0)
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

local function Band(w, color, state, detail)
  w.state:SetText(state or "")
  w.state:SetTextColor(color[1], color[2], color[3])
  w.detail:SetText(detail or "")
  if not w.card and w.band.SetBackdropBorderColor then
    w.band:SetBackdropBorderColor(color[1], color[2], color[3], 0.9)
    w.band:SetBackdropColor(color[1], color[2], color[3], 0.10)
  end
end

local lastSell -- the last selling line that wasn't just "waiting"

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
    local color = ({ go = GREEN, idle = GRAY, stop = RED })[ld.tone or "idle"] or GRAY
    Band(w, color, ld.next or "", ld.why or "")
  elseif deal.view == "favorites" then
    if deal.state == "deal" then
      Band(w, GREEN, "Deal: " .. Name(deal.item), deal.under .. "% under max at " .. Coins(deal.price))
    else
      Band(w, GRAY, "No deals in favorites", "Refreshing")
    end
  elseif deal.state == "deal" then
    Band(w, GREEN, "Buy", deal.units .. " under max")
  elseif deal.state == "bait" then
    Band(w, YELLOW, "Bait", deal.units .. " under max, need " .. deal.min_qty)
  elseif deal.state == "none" then
    Band(w, GRAY, "Nothing under max", "Watching for new listings")
  elseif deal.state == "off" then
    Band(w, RED, "Not in the plan", "Going back to favorites")
  else
    Band(w, GRAY, "Loading", "")
  end
  -- A real block (can't afford, holding enough, price moved) shows under the band.
  if d.tone == "stop" and d.why and d.why ~= "" and st.view ~= "sell" then w.detail:SetText("|cffff7777" .. d.why .. "|r") end

  local showItem = deal and deal.view == "commodity"
  for _, f in ipairs({ w.item, w.maxLabel, w.max, w.cheapLabel, w.cheap }) do f:SetShown(showItem and true or false) end
  local bottom = w.band
  if showItem then
    w.item:SetText(Name(deal.item))
    w.max:SetText(deal.max and Coins(deal.max) or "|cffff7777none|r")
    w.cheap:SetText(deal.cheapest and Coins(deal.cheapest) or "-")
    bottom = w.cheapLabel
  end

  w.rule:ClearAllPoints()
  w.rule:SetPoint("TOPLEFT", bottom, "BOTTOMLEFT", showItem and 0 or 2, -10)
  w.rule:SetPoint("RIGHT", w, "RIGHT", -10, 0)
  w.session:ClearAllPoints()
  w.session:SetPoint("TOPLEFT", w.rule, "BOTTOMLEFT", 0, -8)
  -- The whole session, every item: profit first, then wins and units. Per-buy profit is in chat.
  local wins, tries, units = 0, 0, 0
  for _, x in pairs(st.session) do wins, tries, units = wins + x.wins, tries + x.tries, units + x.units end
  w.session:SetText("Session   " .. SignedCoins(st.session_profit))
  w.stats:ClearAllPoints()
  w.stats:SetPoint("TOPLEFT", w.session, "BOTTOMLEFT", 0, -4)
  w.stats:SetText(tries > 0 and ("won |cffffd100%d|r of %d   %d units"):format(wins, tries, units) or "")
  w:SetHeight((showItem and 186 or 112) + (tries > 0 and 14 or 0) + math.max(0, (w.band:GetHeight() or 46) - 46))
  -- Grow sideways to fit the longest line, so nothing pokes out as numbers grow.
  local widest = 0
  for _, f in ipairs({ w.state, w.detail, w.item, w.session, w.stats }) do
    if f:IsShown() and f.GetStringWidth then widest = math.max(widest, f:GetStringWidth() or 0) end
  end
  for _, pair in ipairs({ { w.maxLabel, w.max }, { w.cheapLabel, w.cheap } }) do
    if pair[2]:IsShown() and pair[2].GetStringWidth then
      widest = math.max(widest, (pair[1]:GetStringWidth() or 0) + 8 + (pair[2]:GetStringWidth() or 0))
    end
  end
  w:SetWidth(math.max(270, math.ceil(widest) + 40))
  -- The band keeps the card's own shape (552 x 121), and its gold border lights up when
  -- what's on screen is worth buying.
  if w.card then
    local bw = (w:GetWidth() or 270) - 16
    w.band:SetHeight(math.max(46, math.floor(bw * 121 / 552 + 0.5)))
    if w.cardSelected then w.cardSelected:SetShown(deal ~= nil and deal.state == "deal" and st.view ~= "sell") end
  end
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
  end
end

BINDING_HEADER_WBTRADER = "wb_Trader"
BINDING_NAME_WBTRADER_MAIN = "Trade (one button: refresh, jump, quote, buy)"
BINDING_NAME_WBTRADER_SELL = "Sell next stack (any AH tab)"
BINDING_NAME_WBTRADER_STAY = "Stay on the open item"
