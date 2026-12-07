-- wb_Trader fact log (game side). Pure Lua: no WoW API, so it's tested outside the game.
--
-- Saved as wb_TraderFacts = { machine, counters = { [machine] = n }, rows = { fact, ... } }.
-- Rows are append-only. A row is dropped only when it is both older than KEEP_DAYS (3) and
-- already counted in the plan's basis (the planner has it, so it's safe in sync/).
--
-- At login the core's starting state comes from the plan's basis (cost basis and mail
-- seen across every machine, as of the facts the planner had) plus this machine's own
-- rows the planner hasn't seen yet, replayed through Core.Account.

local _, ns = ...
ns = ns or {}
local Core = ns.Core

local Facts = {}
Facts.KEEP_DAYS = 3

-- "pc:10482" -> "pc", 10482
function Facts.Split(id)
  local m, n = tostring(id):match("^(.*):(%d+)$")
  return m, tonumber(n)
end

-- Make sure the saved table has its parts, and pick up this machine's counter.
function Facts.Open(saved, machine)
  saved = type(saved) == "table" and saved or {}
  saved.rows = saved.rows or {}
  saved.counters = saved.counters or {}
  saved.machine = machine
  -- Never reuse a number: the counter is at least the highest id already in the log.
  local top = saved.counters[machine] or 0
  for _, f in ipairs(saved.rows) do
    local m, n = Facts.Split(f.id)
    if m == machine and n and n > top then top = n end
  end
  saved.counters[machine] = top
  return saved
end

-- Keep the facts a step produced, and the counter that numbered them.
function Facts.Append(log, facts, counter)
  for _, f in ipairs(facts or {}) do log.rows[#log.rows + 1] = f end
  if counter and counter > (log.counters[log.machine] or 0) then log.counters[log.machine] = counter end
end

local function Synced(plan, machine)
  local b = plan and plan.basis
  return b and b.synced and b.synced[machine] or 0
end

-- Drop rows the planner already has that are older than KEEP_DAYS. Returns how many went.
function Facts.Prune(log, plan, now)
  local cutoff = now - Facts.KEEP_DAYS * 86400
  local keep, dropped = {}, 0
  for _, f in ipairs(log.rows) do
    local m, n = Facts.Split(f.id)
    if (f.t or 0) < cutoff and n and n <= Synced(plan, m) then
      dropped = dropped + 1
    else
      keep[#keep + 1] = f
    end
  end
  log.rows = keep
  return dropped
end

local function Copy(t)
  local o = {}
  for k, v in pairs(t or {}) do o[k] = type(v) == "table" and Copy(v) or v end
  return o
end

-- What Core.new needs: machine, counter, cost basis, mail already counted.
function Facts.Login(log, plan)
  local b = plan and plan.basis or {}
  local costs, mail_seen = Copy(b.costs), Copy(b.mail_seen)
  local flips = {}
  for _, item in ipairs(b.flips or {}) do flips[item] = true end
  local lots = {}
  for item, list in pairs(b.lots or {}) do
    local t = {}
    for i, l in ipairs(list) do t[i] = { qty = l[1], total = l[2] } end
    lots[tonumber(item) or item] = t
  end
  local rows = {}
  for _, f in ipairs(log.rows) do
    local m, n = Facts.Split(f.id)
    if n and n > Synced(plan, m) then rows[#rows + 1] = { n = n, m = m, f = f } end
  end
  table.sort(rows, function(a, c)
    if a.m ~= c.m then return a.m < c.m end
    return a.n < c.n
  end)
  -- Hand maxes set since the plan was built (older ones are already in the plan's max).
  local overrides = {}
  for _, r in ipairs(rows) do
    Core.Account(costs, mail_seen, r.f)
    if r.f.kind == "bought" and r.f.item and r.f.src == nil then
      flips[r.f.item] = true
      Core.AddLot(lots, r.f.item, r.f.qty, r.f.total)
    end
    if r.f.kind == "setting" and r.f.name == "max" and r.f.item then
      overrides[r.f.item] = r.f.value or false
    end
  end
  for k, v in pairs(overrides) do if v == false then overrides[k] = nil end end
  return { machine = log.machine, counter = log.counters[log.machine] or 0, costs = costs, mail_seen = mail_seen,
    overrides = overrides, flips = flips, lots = lots }
end

ns.Facts = Facts
return Facts
