-- Cover: a full-screen dark spreadsheet over the game, showing this session's trading
-- as a budget. Generic on purpose (no real product's name, logo or look). Toggle it
-- with the Cover keybind, /trader cover or /run wb_Trader_Cover(). The trade key keeps
-- working underneath: the AH stays open behind it and nothing here sends anything.
-- Game sound is muted while it's up and restored after, and the game window is maximized
-- (borderless fullscreen) while it's up and put back after. Escape is left alone, since
-- the game's Escape would also close the AH.

local _, ns = ...
local Core = ns.Core
local S = ns.Shell

-- Warm dark grays, off-white text, one muted orange accent.
local C = {
  page = { 0.122, 0.118, 0.114 },
  chrome = { 0.149, 0.145, 0.137 },
  header = { 0.180, 0.176, 0.168 },
  line = { 0.235, 0.231, 0.220 },
  text = { 0.910, 0.902, 0.863 },
  muted = { 0.612, 0.604, 0.573 },
  accent = { 0.851, 0.467, 0.341 },
}
local FONT = "Fonts\\ARIALN.TTF"
local TOP, MENU, TOOLS, FORMULA, COLHEAD, ROWH, ROWNUM, TABS = 40, 24, 32, 26, 22, 21, 44, 30
local COLS = { -- the budget's columns; any space left is plain empty columns
  { w = 230, head = "Line item" }, { w = 70, head = "Qty", right = true },
  { w = 100, head = "Unit cost", right = true }, { w = 100, head = "Total", right = true },
  { w = 80, head = "Margin", right = true }, { w = 300, head = "Notes" },
}
local EXTRA_W = 100
local LEDGER_MAX = 60

local F -- the cover frame, built on first use
local ledger = {} -- this session's buys and posts, newest first

local function Name(item) return (wb_TraderNames and wb_TraderNames[item]) or ("Item " .. tostring(item)) end
local function Num(copper, places)
  if not copper then return "" end
  local s = ("%." .. (places or 2) .. "f"):format(copper / 10000)
  local int, dec = s:match("^(-?%d+)(%.?%d*)$")
  if not int then return s end
  int = int:reverse():gsub("(%d%d%d)", "%1,"):reverse():gsub("^(-?),", "%1")
  return int .. dec
end

local function Fill(tex, c, a) tex:SetColorTexture(c[1], c[2], c[3], a or 1) end
local function Rect(parent, layer, c)
  local t = parent:CreateTexture(nil, layer or "BACKGROUND")
  Fill(t, c)
  return t
end
local function Label(parent, size, c, justify)
  local s = parent:CreateFontString(nil, "OVERLAY")
  if not (s.SetFont and pcall(s.SetFont, s, FONT, size or 12, "")) then
    if s.SetFontObject then s:SetFontObject("GameFontHighlightSmall") end
  end
  if s.SetTextColor then s:SetTextColor((c or C.text)[1], (c or C.text)[2], (c or C.text)[3]) end
  if s.SetJustifyH then s:SetJustifyH(justify or "LEFT") end
  if s.SetWordWrap then s:SetWordWrap(false) end
  return s
end

local function ColLetter(i)
  local s = ""
  while i > 0 do
    local r = (i - 1) % 26
    s = string.char(65 + r) .. s
    i = math.floor((i - 1) / 26)
  end
  return s
end

local function Build()
  F = CreateFrame("Frame", "wb_TraderCover", UIParent)
  F:SetAllPoints(UIParent)
  F:SetFrameStrata("FULLSCREEN_DIALOG")
  F:EnableMouse(true) -- clicks don't reach the game behind it
  F:Hide()
  local W = (UIParent.GetWidth and UIParent:GetWidth()) or 1920
  local H = (UIParent.GetHeight and UIParent:GetHeight()) or 1080
  if W == 0 then W, H = 1920, 1080 end
  local bg = Rect(F, "BACKGROUND", C.page)
  bg:SetAllPoints(F)

  -- Title bar: a plain document mark, the title, and a saved note on the right.
  local y = 0
  local top = Rect(F, "BORDER", C.chrome)
  top:SetPoint("TOPLEFT", 0, 0); top:SetPoint("TOPRIGHT", 0, 0); top:SetHeight(TOP + MENU + TOOLS)
  local mark = Rect(F, "ARTWORK", C.accent)
  mark:SetSize(18, 22); mark:SetPoint("TOPLEFT", 14, -9)
  local title = Label(F, 15, C.text)
  title:SetPoint("TOPLEFT", 42, -8); title:SetText("Q4 Budget")
  local saved = Label(F, 11, C.muted)
  saved:SetPoint("TOPLEFT", title, "TOPRIGHT", 14, -2); saved:SetText("All changes saved")
  local who = Label(F, 11, C.muted, "RIGHT")
  who:SetPoint("TOPRIGHT", -16, -12); who:SetText("Share")
  y = y + TOP
  local menu = Label(F, 12, C.muted)
  menu:SetPoint("TOPLEFT", 42, -(y + 4))
  menu:SetText("File      Edit      View      Insert      Format      Data      Tools      Extensions      Help")
  y = y + MENU
  local tools = Label(F, 12, C.muted)
  tools:SetPoint("TOPLEFT", 16, -(y + 9))
  tools:SetText("Undo   Redo   Print     |     100%     |     $     %     .0     .00     123     |     Default     |     -   10   +     |     B     I     S     A")
  y = y + TOOLS

  -- Formula bar: the selected cell's name and contents.
  local fbar = Rect(F, "BORDER", C.page)
  fbar:SetPoint("TOPLEFT", 0, -y); fbar:SetPoint("TOPRIGHT", 0, -y); fbar:SetHeight(FORMULA)
  local fl = Rect(F, "ARTWORK", C.line)
  fl:SetPoint("TOPLEFT", 0, -(y + FORMULA - 1)); fl:SetPoint("TOPRIGHT", 0, -(y + FORMULA - 1)); fl:SetHeight(1)
  F.cellName = Label(F, 12, C.text)
  F.cellName:SetPoint("TOPLEFT", 14, -(y + 7)); F.cellName:SetWidth(60)
  local fx = Label(F, 12, C.muted)
  fx:SetPoint("TOPLEFT", 84, -(y + 7)); fx:SetText("fx")
  F.formula = Label(F, 12, C.text)
  F.formula:SetPoint("TOPLEFT", 110, -(y + 7)); F.formula:SetPoint("RIGHT", F, "RIGHT", -14, 0)
  y = y + FORMULA

  -- Column x positions: the budget's columns, then empty ones to the edge.
  local xs, widths = {}, {}
  local x = ROWNUM
  local i = 1
  while x < W do
    local w = (COLS[i] and COLS[i].w) or EXTRA_W
    xs[i], widths[i] = x, w
    x = x + w
    i = i + 1
  end
  F.xs, F.widths = xs, widths
  local gridTop = y
  local rows = math.max(10, math.floor((H - gridTop - COLHEAD - TABS) / ROWH))
  F.rows = rows

  -- Headers: column letters across, row numbers down.
  local ch = Rect(F, "BORDER", C.header)
  ch:SetPoint("TOPLEFT", 0, -gridTop); ch:SetPoint("TOPRIGHT", 0, -gridTop); ch:SetHeight(COLHEAD)
  local rh = Rect(F, "BORDER", C.header)
  rh:SetPoint("TOPLEFT", 0, -gridTop); rh:SetWidth(ROWNUM); rh:SetHeight(COLHEAD + rows * ROWH)
  for c = 1, #xs do
    local l = Label(F, 11, C.muted, "CENTER")
    l:SetPoint("TOPLEFT", xs[c], -(gridTop + 5)); l:SetWidth(widths[c]); l:SetText(ColLetter(c))
    local v = Rect(F, "ARTWORK", C.line)
    v:SetPoint("TOPLEFT", xs[c], -gridTop); v:SetWidth(1); v:SetHeight(COLHEAD + rows * ROWH)
  end
  for r = 0, rows do
    local h = Rect(F, "ARTWORK", C.line)
    h:SetPoint("TOPLEFT", 0, -(gridTop + COLHEAD + r * ROWH)); h:SetPoint("RIGHT", F, "RIGHT", 0, 0); h:SetHeight(1)
    if r >= 1 then
      local n = Label(F, 11, C.muted, "CENTER")
      n:SetPoint("TOPLEFT", 0, -(gridTop + COLHEAD + (r - 1) * ROWH + 5)); n:SetWidth(ROWNUM); n:SetText(tostring(r))
    end
  end

  -- Cells for the budget's columns.
  F.cells = {}
  for r = 1, rows do
    F.cells[r] = {}
    for c = 1, #COLS do
      local s = Label(F, 12, C.text, COLS[c].right and "RIGHT" or "LEFT")
      s:SetPoint("TOPLEFT", xs[c] + 6, -(gridTop + COLHEAD + (r - 1) * ROWH + 5))
      s:SetWidth(widths[c] - 12)
      F.cells[r][c] = s
    end
  end
  F.gridTop = gridTop

  -- The selected cell's outline (A2, the status line).
  local sel = {}
  for k = 1, 4 do sel[k] = Rect(F, "OVERLAY", C.accent) end
  local sx, sy, sw = xs[1], gridTop + COLHEAD + ROWH, widths[1]
  sel[1]:SetPoint("TOPLEFT", sx, -sy); sel[1]:SetSize(sw + 1, 2)
  sel[2]:SetPoint("TOPLEFT", sx, -(sy + ROWH - 1)); sel[2]:SetSize(sw + 1, 2)
  sel[3]:SetPoint("TOPLEFT", sx, -sy); sel[3]:SetSize(2, ROWH + 1)
  sel[4]:SetPoint("TOPLEFT", sx + sw - 1, -sy); sel[4]:SetSize(2, ROWH + 1)

  -- Sheet tabs along the bottom, with a sum on the right like a status bar.
  local tb = Rect(F, "BORDER", C.chrome)
  tb:SetPoint("BOTTOMLEFT", 0, 0); tb:SetPoint("BOTTOMRIGHT", 0, 0); tb:SetHeight(TABS)
  local plus = Label(F, 14, C.muted)
  plus:SetPoint("BOTTOMLEFT", 16, 8); plus:SetText("+")
  local tx = 48
  for k, name in ipairs({ "Q4 Budget", "Forecast", "Notes" }) do
    local t = Label(F, 12, k == 1 and C.text or C.muted)
    t:SetPoint("BOTTOMLEFT", tx, 9); t:SetText(name)
    if k == 1 then
      local u = Rect(F, "OVERLAY", C.accent)
      u:SetPoint("BOTTOMLEFT", tx - 6, 0); u:SetSize(86, 2)
    end
    tx = tx + 100
  end
  F.sum = Label(F, 12, C.muted, "RIGHT")
  F.sum:SetPoint("BOTTOMRIGHT", -16, 9)
end

local function Row(r, a, b, c, d, e, f)
  local cells = F.cells[r]
  if not cells then return end
  local v = { a, b, c, d, e, f }
  for k = 1, #COLS do cells[k]:SetText(v[k] or "") end
end

local function Update()
  if not (F and F:IsShown()) then return end
  local st = S and S.st
  for r = 1, F.rows do Row(r) end
  Row(1, "Line item", "Qty", "Unit cost", "Total", "Margin", "Notes")
  if not st then return end

  -- Row 2: what's on screen, as a budget note (the selected cell).
  local deal = Core and Core.Deal(st)
  local item, note = "Watchlist", "Reviewing"
  if deal and deal.view == "favorites" then
    item = deal.state == "deal" and Name(deal.item) or "Watchlist"
    note = deal.state == "deal" and ("Under budget by " .. deal.under .. "%") or "No variance"
  elseif deal then
    item = Name(st.item)
    if deal.state == "deal" then note = "Under budget: " .. deal.units .. " units"
    elseif deal.state == "checking" then note = "Pending review"
    elseif deal.state == "bait" then note = "Partial: " .. deal.units .. " of " .. deal.min_qty
    elseif deal.state == "off" then note = "Out of scope"
    else note = "On budget" end
  elseif st.view == "sell" then
    item, note = "Receivables", "Processing"
  end
  local unitMax = deal and deal.max
  Row(2, item, "", unitMax and Num(unitMax, 4) or "", "", "", note)
  F.cellName:SetText("A2")
  F.formula:SetText(item .. "  -  " .. note)

  -- Rows 3-4: the session's totals.
  local wins, tries, units = 0, 0, 0
  for _, x in pairs(st.session or {}) do wins, tries, units = wins + x.wins, tries + x.tries, units + x.units end
  Row(3, "Session total", tostring(units), "", Num(st.session_profit or 0), "", "Net")
  Row(4, "Approval rate", ("%d / %d"):format(wins, tries), "", "",
    tries > 0 and ("%.1f%%"):format(100 * wins / tries) or "", "")

  -- Then the ledger, newest first.
  local r = 6
  for _, e in ipairs(ledger) do
    if r > F.rows then break end
    Row(r, e.name, tostring(e.qty), e.unit and Num(e.unit, 4) or "", e.total and Num(e.total) or "",
      e.margin and ("%.1f%%"):format(e.margin) or "", e.note)
    r = r + 1
  end
  F.sum:SetText("Sum: " .. Num(st.session_profit or 0))
end

-- Keep a ledger from the same results the chat lines use.
local function Record(c)
  if not c then return end
  local e
  if c.kind == "bought" and c.qty and c.qty > 0 then
    e = { name = Name(c.item), qty = c.qty, total = c.total, unit = c.total and c.total / c.qty,
      margin = (c.total and c.total > 0 and c.profit) and 100 * c.profit / c.total or nil, note = "Purchase" }
  elseif c.kind == "posted" and c.qty and c.qty > 0 then
    e = { name = Name(c.item), qty = c.qty, unit = c.price, total = c.price and c.price * c.qty,
      margin = (c.price and c.price > 0 and c.profit) and 100 * c.profit / (c.price * c.qty) or nil, note = "Listed" }
  elseif c.kind == "failed" then
    e = { name = Name(c.item), qty = 0, note = "Variance: " .. tostring(c.reason or "") }
  end
  if not e then return end
  table.insert(ledger, 1, e)
  if #ledger > LEDGER_MAX then ledger[#ledger] = nil end
end

local chat = wb_Trader_Chat
wb_Trader_Chat = function(c)
  if chat then chat(c) end
  Record(c)
end
local render = wb_Trader_Render
wb_Trader_Render = function(...)
  if render then render(...) end
  Update()
end

-- Display mode: gxMaximize 1 is borderless fullscreen, 0 a normal window. The way a
-- change is applied differs by client, so try each known call; if none works, say so
-- once in chat and carry on (the cover still covers the game window).
local savedMax, warned
local function ApplyDisplay()
  for _, fn in ipairs({ "UpdateWindow", "RestartGx" }) do
    if type(_G[fn]) == "function" and pcall(_G[fn]) then return true end
  end
  return false
end
local function Fullscreen(on)
  if not (GetCVar and SetCVar) then return end
  local ok, cur = pcall(GetCVar, "gxMaximize")
  if not ok or cur == nil then return end
  if on then
    if cur == "1" then return end -- already fullscreen: leave it as it is afterwards too
    savedMax = cur
    pcall(SetCVar, "gxMaximize", "1")
  else
    if savedMax == nil then return end
    pcall(SetCVar, "gxMaximize", savedMax)
    savedMax = nil
  end
  if not ApplyDisplay() and not warned then
    warned = true
    print("|cffaaaaaaTrader cover: this client didn't let the addon switch fullscreen; the cover still works.|r")
  end
end

local savedSound
function wb_Trader_Cover(show)
  if not F then Build() end
  if show == nil then show = not F:IsShown() end
  if show then
    if GetCVar and SetCVar and savedSound == nil then
      local ok, v = pcall(GetCVar, "Sound_EnableAllSound")
      if ok then savedSound = v; pcall(SetCVar, "Sound_EnableAllSound", "0") end
    end
    Fullscreen(true)
    F:Show()
    Update()
  else
    F:Hide()
    Fullscreen(false)
    if savedSound ~= nil and SetCVar then pcall(SetCVar, "Sound_EnableAllSound", savedSound) end
    savedSound = nil
  end
end
wb_Trader_CoverLedger = ledger -- for tests

BINDING_NAME_WBTRADER_COVER = "Cover (spreadsheet over the game)"
