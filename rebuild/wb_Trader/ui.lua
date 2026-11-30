-- wb_Trader window, chat lines and slash command. Reads the shell's state; never
-- trades. Kept small on purpose: what the next press does, the open item, the plan.

local _, ns = ...
local Core = ns.Core
local S = ns.Shell

local function C(c) return c and Core.Coins(c) or "-" end
local function Signed(c)
  if not c then return "|cff888888?|r" end
  return (c < 0 and "|cffff5555-" or "|cff55ff55+") .. Core.Coins(math.abs(c)) .. "|r"
end
local function Name(item) return (wb_TraderNames and wb_TraderNames[item]) or ("item " .. tostring(item)) end

-- Chat ----------------------------------------------------------------------------

function wb_Trader_Chat(c)
  local f = DEFAULT_CHAT_FRAME
  if not (f and c) then return end
  local line
  if c.kind == "bought" then
    line = "|cffffd100Bought|r " .. c.qty .. " " .. Name(c.item) .. "  " .. Signed(c.profit)
      .. "  |cffaaaaaasession|r " .. Signed(c.session_total)
  elseif c.kind == "posted" then
    line = "|cff66ccffPosted|r " .. c.qty .. " " .. Name(c.item) .. " at " .. C(c.price) .. "  " .. Signed(c.profit)
  elseif c.kind == "failed" then
    line = "|cffff7777Missed|r " .. Name(c.item) .. "  |cff888888" .. tostring(c.reason or "") .. "|r"
  else
    line = tostring(c.kind) .. " " .. Name(c.item)
  end
  f:AddMessage(line)
end

-- Money box: "1g 50s", "75s", "120c", "1.50.0" (g.s.c) or plain copper. Empty clears.
local function ParseCoins(text)
  text = (text or ""):lower():gsub("%s+", "")
  if text == "" then return nil, true end
  local g, s, c = text:match("^(%d+)%.(%d+)%.(%d+)$")
  if g then return tonumber(g) * 10000 + tonumber(s) * 100 + tonumber(c) end
  if text:match("^%d+$") then return tonumber(text) end
  local total, rest = 0, text
  for n, unit in text:gmatch("(%d+)([gsc])") do
    total = total + tonumber(n) * (unit == "g" and 10000 or unit == "s" and 100 or 1)
  end
  rest = rest:gsub("%d+[gsc]", "")
  if rest ~= "" or total == 0 then return nil end
  return total
end
wb_Trader_ParseCoins = ParseCoins

-- Window ---------------------------------------------------------------------------

local W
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

  W.title = W:CreateFontString(nil, "OVERLAY", "GameFontNormal")
  W.title:SetPoint("TOPLEFT", 10, -8)
  W.plan = W:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  W.plan:SetPoint("TOPRIGHT", -10, -10)

  W.next = CreateFrame("Frame", nil, W, "BackdropTemplate")
  W.next:SetPoint("TOPLEFT", 8, -26)
  W.next:SetPoint("TOPRIGHT", -8, -26)
  W.next:SetHeight(42)
  if W.next.SetBackdrop then
    W.next:SetBackdrop({ edgeFile = "Interface\\Buttons\\WHITE8X8", edgeSize = 2 })
  end
  W.nextText = W.next:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
  W.nextText:SetPoint("TOPLEFT", 8, -7)
  W.nextText:SetPoint("RIGHT", -8, 0)
  W.nextText:SetJustifyH("LEFT")
  W.why = W.next:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  W.why:SetPoint("TOPLEFT", W.nextText, "BOTTOMLEFT", 0, -3)
  W.why:SetPoint("RIGHT", -8, 0)
  W.why:SetJustifyH("LEFT")

  W.item = W:CreateFontString(nil, "OVERLAY", "GameFontNormal")
  W.item:SetPoint("TOPLEFT", W.next, "BOTTOMLEFT", 2, -10)
  W.item:SetPoint("RIGHT", -80, 0)
  W.item:SetJustifyH("LEFT")

  W.stay = CreateFrame("CheckButton", nil, W, "UICheckButtonTemplate")
  W.stay:SetSize(22, 22)
  W.stay:SetPoint("TOPRIGHT", W.next, "BOTTOMRIGHT", -36, -6)
  W.stayText = W:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  W.stayText:SetPoint("LEFT", W.stay, "RIGHT", 0, 0)
  W.stayText:SetText("Stay")
  W.stay:SetScript("OnClick", function() wb_Trader_Press("stay") end)

  W.max = W:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  W.max:SetPoint("TOPLEFT", W.item, "BOTTOMLEFT", 0, -6)
  W.max:SetJustifyH("LEFT")

  W.box = CreateFrame("EditBox", "wb_TraderMaxBox", W, "InputBoxTemplate")
  W.box:SetSize(80, 18)
  W.box:SetAutoFocus(false)
  W.box:SetPoint("TOPRIGHT", W.next, "BOTTOMRIGHT", -2, -30)
  W.boxLabel = W:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  W.boxLabel:SetPoint("RIGHT", W.box, "LEFT", -6, 0)
  W.boxLabel:SetText("your max")
  W.box:SetScript("OnEnterPressed", function(self)
    local st = S.st
    local v, clear = ParseCoins(self:GetText())
    if st and st.item and (v or clear) then wb_Trader_SetMax(st.item, v) end
    self:ClearFocus()
  end)
  W.box:SetScript("OnEscapePressed", function(self) self:ClearFocus() wb_Trader_Render() end)

  W.session = W:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  W.session:SetPoint("TOPLEFT", W.max, "BOTTOMLEFT", 0, -6)
  W.session:SetPoint("RIGHT", -10, 0)
  W.session:SetJustifyH("LEFT")

  W.foot = W:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  W.foot:SetPoint("BOTTOMLEFT", 10, 8)
  W.foot:SetPoint("RIGHT", -10, 0)
  W.foot:SetJustifyH("LEFT")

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

local function Suggestions(st)
  local s = st.plan.suggest
  if type(s) ~= "table" then return "" end
  local parts = {}
  local function names(list)
    local out = {}
    for i, x in ipairs(list or {}) do
      if i > 3 then out[#out + 1] = "..." break end
      out[#out + 1] = Name(x.item)
    end
    return table.concat(out, ", ")
  end
  if s.star and #s.star > 0 then parts[#parts + 1] = "Star: " .. names(s.star) end
  if s.unstar and #s.unstar > 0 then parts[#parts + 1] = "Unstar: " .. names(s.unstar) end
  return table.concat(parts, "\n")
end

function wb_Trader_Render()
  local w = W
  local st = S.st
  if not (w and w:IsShown() and st) then return end
  local d = S.disp or {}
  w.title:SetText("wb_Trader")
  w.plan:SetText(PlanAge(st))
  w.nextText:SetText(d.next or "")
  w.why:SetText(d.why or "")
  local col = ({ go = { 0.2, 0.9, 0.3 }, wait = { 1, 0.82, 0 }, idle = { 0.5, 0.5, 0.5 }, stop = { 1, 0.3, 0.3 } })[d.tone or "idle"]
  if w.next.SetBackdropBorderColor and col then w.next:SetBackdropBorderColor(col[1], col[2], col[3], 1) end

  local item = st.item
  local showItem = item and st.view == "commodity"
  for _, f in ipairs({ w.item, w.max, w.stay, w.stayText, w.box, w.boxLabel }) do f:SetShown(showItem and true or false) end
  if showItem then
    local pi = Core.PlanItem(st, item)
    w.item:SetText(Name(item))
    local m = Core.EffectiveMax(st, item, st.listings[item] and st.listings[item].tiers)
    local planMax = st.plan.items[item] and st.plan.items[item].max
    local line = "max " .. C(m)
    if st.overrides[item] then line = line .. "  |cffaaaaaa(yours; plan " .. C(planMax) .. ")|r"
    elseif not pi then line = "|cffff7777not in the plan|r"
    elseif pi.enabled == false then line = "|cffff7777off in the plan|r" end
    w.max:SetText(line)
    w.stay:SetChecked(st.stay == item)
    if not w.box:HasFocus() then w.box:SetText(st.overrides[item] and C(st.overrides[item]) or "") end
    local s = st.session[item]
    w.session:SetText(s and s.tries > 0 and (s.wins .. " of " .. s.tries .. " won, " .. s.units .. " units  " .. Signed(s.profit)) or "")
  else
    w.session:SetText(st.session_profit ~= 0 and ("This visit " .. Signed(st.session_profit)) or "")
  end
  w.foot:SetText(Suggestions(st))
  local h = 90 + (showItem and 70 or 20) + (w.foot:GetText() ~= "" and 30 or 0)
  w:SetHeight(h)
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

-- Slash ------------------------------------------------------------------------------

SLASH_WBTRADER1 = "/trader"
SlashCmdList.WBTRADER = function(arg)
  arg = (arg or ""):lower()
  local st = S.st
  if arg == "window" then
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
  end
end

BINDING_HEADER_WBTRADER = "wb_Trader"
BINDING_NAME_WBTRADER_MAIN = "Trade (one button: refresh, jump, quote, buy)"
BINDING_NAME_WBTRADER_SELL = "Sell next stack (any AH tab)"
BINDING_NAME_WBTRADER_STAY = "Stay on the open item"
