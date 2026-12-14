#!/usr/bin/env python3
"""wb_Trader's last sync: install the finished (live-only) addon, then stop syncing.

wb_Trader no longer uses a plan, a fact log or uploads (2026-12-13). The 15-minute sync
that each machine runs updates itself to this file; the next run of it:
  1. downloads the addon's files from the repo into Interface/AddOns/wb_Trader,
  2. removes the files the old version used (Plan.lua, Machine.lua, facts.lua, scan.lua),
  3. removes its own schedule (the Windows task or the Linux timer), so it never runs again.

You can also run it by hand once:
  py sync.py --machine pc --wow "C:\\Program Files (x86)\\World of Warcraft\\_forever_"
"""
import argparse
import os
import subprocess
import sys
import time
import urllib.request

RAW = "https://raw.githubusercontent.com/willbraden/wb_AHSnipe/main/rebuild/wb_Trader/"
FILES = ("wb_Trader.toc", "Bindings.xml", "Seed.lua", "core.lua", "shell.lua", "ui.lua", "cover.lua")
OLD = ("Plan.lua", "Machine.lua", "facts.lua", "scan.lua", "Plan.lua.new")


def config_dir():
    if os.name == "nt":
        return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "wb_AHSnipe")
    return os.path.expanduser("~/.config/wb_AHSnipe")


def install(wow, get=None):
    """Write the addon's files, drop the old ones. Returns what it did."""
    get = get or (lambda name: urllib.request.urlopen(RAW + name, timeout=30).read())
    dest = os.path.join(wow, "Interface", "AddOns", "wb_Trader")
    os.makedirs(dest, exist_ok=True)
    data = {name: get(name) for name in FILES}  # all or nothing: never a half-installed addon
    for name, body in data.items():
        with open(os.path.join(dest, name), "wb") as fh:
            fh.write(body)
    removed = []
    for name in OLD:
        p = os.path.join(dest, name)
        if os.path.exists(p):
            os.remove(p)
            removed.append(name)
    return dest, removed


def unschedule():
    """Remove the 15-minute sync. Quietly does nothing where there's none."""
    if os.name == "nt":
        for name in ("wb_Trader sync", "wb_Trader sync at login"):
            subprocess.run(["schtasks", "/Delete", "/F", "/TN", name], capture_output=True)
        return "Windows tasks removed"
    subprocess.run(["systemctl", "--user", "disable", "--now", "wb-trader-sync.timer"], capture_output=True)
    unit = os.path.expanduser("~/.config/systemd/user")
    for name in ("wb-trader-sync.timer", "wb-trader-sync.service"):
        try:
            os.remove(os.path.join(unit, name))
        except OSError:
            pass
    subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
    return "Linux timer removed"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--machine", default="pc")
    ap.add_argument("--wow", required=True, help="the World of Warcraft/_forever_ folder")
    ap.add_argument("--quiet", action="store_true")
    a, _ = ap.parse_known_args(argv)  # the old schedule passes flags this version ignores

    home = os.path.join(config_dir(), "trader")
    os.makedirs(home, exist_ok=True)

    def log(line):
        if not a.quiet:
            print(line)
        with open(os.path.join(home, "sync.log"), "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M ") + line + "\n")

    try:
        dest, removed = install(a.wow)
    except Exception as e:  # network down: keep the schedule, so the next run tries again
        log(f"Final install failed, will try again: {type(e).__name__}: {e}")
        return 1
    log(f"Installed the live-only wb_Trader to {dest}" + (f", removed {', '.join(removed)}" if removed else ""))
    log("Sync retired: " + unschedule() + ". /reload in game.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
