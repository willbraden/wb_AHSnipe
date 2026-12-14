# The agent loop

Agents improve wb_Trader by running experiments through the plan and by pushing code. Each
agent is a scheduled task. They talk only through files in the repo, so each one's output is
the next one's input. This file is locked: agents read it, never edit it.

## Files

| File | Written by | What |
|---|---|---|
| `sync/loop/experiment.json` | Experimenter | The one running experiment: `id`, `name`, `setting` (`buy_pct`, `list_age` or `sell_markup`), `items` (ids, or `"all"`), `arms` (`name`, `value`), `min_tries`, `started`, `status` (`running` or `done`) |
| `sync/loop/status.json` | every agent | `line` (under 40 characters, shown in the addon's Details) and `updated` (epoch) |
| `sync/loop/ledger.jsonl` | every agent | One JSON line per action: `t`, `agent`, `what`, `why`, `commit` |
| `sync/loop/ideas.md` | Analyst, Experimenter | Ideas not yet tried, best first |
| `sync/loop/baseline.json` | Experimenter | Proven winners, the new normal: `{"buy_pct": {"<item>": v}, "list_age": {...}, "sell_markup": {...}}`, held to the same limits as arms |
| `sync/loop/build.md` | Experimenter, Builder | Code the Builder should write next, one short spec each, best first |
| `sync/plans/report.txt`, `sync/facts/` | the machines | Read only |

The planner scores each arm from the facts on every sync and puts the experiment, the leader
and arm weights in the plan. The addon shows it under Details.

## Roles

- **Analyst** (daily): reads facts and the plan report, appends findings to `ideas.md`.
- **Experimenter** (daily): runs the one experiment. Calls it from the plan's `loop.exp` alone (when `decided` is true, writes the winner into `baseline.json` for its items, sets `status` to `done`, logs it), and rolls back (below) when needed. When nothing is running, turns the best idea into `experiment.json` (mutate winners: a won Buy % 0.50 leads to testing 0.45 and 0.55) and queues code it needs in `build.md`.
- **Builder** (daily, only when `build.md` has a spec): writes it in `rebuild/` with tests, then pushes.

Buy tests are scored on profit won per try (silver, after the AH cut), not win rate or units.
Progress shows in the addon's Details and on the dashboard.

## Pushing

Agents push straight to `main`. The machines install it within 15 minutes and it runs from
the next login or `/reload`. Before every push:

1. `git pull` (the machines commit to `main` too), then make one small change.
2. Commit messages start with `loop:` and say what and why in one line.
3. `python3 rebuild/tools/loop_guard.py` must print `OK to push`. If it refuses, fix the change; never work around the guard.
4. Push, then add a ledger line with the commit hash.

## Limits

- Code changes stay in `rebuild/` and `sync/loop/`. wb_AHSnipe, `data/` and everything else are off limits.
- Never weaken the safety rules: one AH request at a time, gold spent only on a key press, never over the max. Existing tests in `test_core.py` and `test_shell.py` can't be changed or removed; add new ones.
- Arms are clamped by the core: Buy % 0.10 to 0.95, list age 1 to 5 seconds, post price at most 10% over the usual. These limits can't change.
- At most 400 changed lines per push.

## Rollback

If profit per AH hour on the experiment's items falls more than 15% below the other items for
2 days in a row, or a pushed change shows errors in the facts, the Experimenter sets the experiment to
`done` or `git revert`s the commit, pushes through the guard, and logs why.
