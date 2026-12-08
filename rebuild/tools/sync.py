#!/usr/bin/env python3
"""wb_Trader sync: one run does the whole loop, on either machine.

  python sync.py --machine pc|deck --wow "<World of Warcraft/_forever_>"   one sync now
  python sync.py ... --install-schedule    also run it every 15 minutes and at login
  python sync.py ... --ask                 ask for the GitHub token if there isn't one

Each run:
  1. pulls sync/ from GitHub into a local copy
  2. copies new facts out of SavedVariables/wb_Trader.lua
  3. imports wb_AHSnipe's saved data again whenever it changed (and TSM's, on the PC)
  4. copies TSM's region prices (AppData.lua) when this machine has them
  5. rebuilds the plan when facts or prices changed, or the plan is 6+ hours old
  6. uploads this machine's new files in one commit (never the other machine's)
  7. where wb_Trader is installed: writes its Plan.lua and Machine.lua and updates its
     files from the repo; also updates these tools
With --data-upload it also runs upload-data.py (wb_AHSnipe's files to data/<machine>/)
when that script sits beside this one. The schedule passes it.

The game only reads Plan.lua at login and only writes its saved data when it
closes or reloads, so the sync can run while you play: it takes effect next login.
Standard library only. Token: same file as upload-data.py (Contents: Read and write).
Without one it syncs read-only: it still builds and installs the plan and updates
the addon, it just can't upload.
"""
import argparse
import base64
import datetime
import glob
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import factlog  # noqa: E402
import import_v1  # noqa: E402
import luadata  # noqa: E402
import planner  # noqa: E402

REPO, BRANCH = "willbraden/wb_AHSnipe", "main"
API = "https://api.github.com"
ADDON_DIR = "rebuild/wb_Trader/"     # the addon's files in the repo
TOOLS_DIR = "rebuild/tools/"         # these tools in the repo
TOOL_FILES = ("sync.py", "factlog.py", "planner.py", "import_v1.py", "luadata.py")
GENERATED = ("Plan.lua", "Machine.lua")
REPLAN_HOURS = 6


def config_dir():
    if os.name == "nt":
        return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "wb_AHSnipe")
    return os.path.expanduser("~/.config/wb_AHSnipe")


def git_sha(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def write_if_changed(path, data):
    if os.path.exists(path) and read_bytes(path) == data:
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)
    return True


# ---------------------------------------------------------------- remotes

class GitHubRemote:
    """The repo on GitHub, through the Git Data API (no git needed)."""

    def __init__(self, token=None):
        # Without a token it still reads the (public) repo, so the plan and addon
        # updates work; only uploads need the token.
        self.read_only = not token
        self.head = {"Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "wb_Trader-sync"}
        if token:
            self.head["Authorization"] = f"Bearer {token}"
        self.shas = None

    def call(self, method, path, body=None):
        req = urllib.request.Request(API + path, method=method, headers=self.head,
                                     data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)

    def list(self):
        """{path: blob sha} for every file in the branch."""
        ref = self.call("GET", f"/repos/{REPO}/git/ref/heads/{BRANCH}")
        self.head_sha = ref["object"]["sha"]
        self.base_tree = self.call("GET", f"/repos/{REPO}/git/commits/{self.head_sha}")["tree"]["sha"]
        tree = self.call("GET", f"/repos/{REPO}/git/trees/{self.base_tree}?recursive=1")
        self.shas = {t["path"]: t["sha"] for t in tree.get("tree", []) if t["type"] == "blob"}
        return self.shas

    def get(self, path):
        if self.read_only:  # raw files don't count against the small no-token API limit
            url = f"https://raw.githubusercontent.com/{REPO}/{self.head_sha}/{path}"
            req = urllib.request.Request(url, headers={"User-Agent": "wb_Trader-sync"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        blob = self.call("GET", f"/repos/{REPO}/git/blobs/{self.shas[path]}")
        return base64.b64decode(blob["content"])

    def put(self, files, message):
        """One commit with every file in {path: bytes}. Retries if the other machine pushed first."""
        for attempt in range(4):
            try:
                if attempt:
                    self.list()
                entries = []
                for path, data in sorted(files.items()):
                    blob = self.call("POST", f"/repos/{REPO}/git/blobs",
                                     {"content": base64.b64encode(data).decode(), "encoding": "base64"})
                    entries.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
                tree = self.call("POST", f"/repos/{REPO}/git/trees", {"base_tree": self.base_tree, "tree": entries})
                commit = self.call("POST", f"/repos/{REPO}/git/commits",
                                   {"message": message, "tree": tree["sha"], "parents": [self.head_sha]})
                self.call("PATCH", f"/repos/{REPO}/git/refs/heads/{BRANCH}", {"sha": commit["sha"]})
                return
            except urllib.error.HTTPError as e:
                if e.code == 422 and attempt < 3:
                    time.sleep(2 + attempt)
                    continue
                raise


class FolderRemote:
    """A plain folder standing in for the repo (tests, or a synced folder later)."""

    def __init__(self, root):
        self.root = root
        self.commits = []

    def list(self):
        out = {}
        for dirpath, _, names in os.walk(self.root):
            for n in names:
                full = os.path.join(dirpath, n)
                rel = os.path.relpath(full, self.root).replace(os.sep, "/")
                out[rel] = git_sha(read_bytes(full))
        return out

    def get(self, path):
        return read_bytes(os.path.join(self.root, path))

    def put(self, files, message):
        for path, data in files.items():
            write_if_changed(os.path.join(self.root, path), data)
        self.commits.append((message, sorted(files)))


# ---------------------------------------------------------------- finding things on this machine

def saved_folder(wow):
    """The SavedVariables folder of the account played last (wb_Trader's, else wb_AHSnipe's)."""
    for name in ("wb_Trader.lua", "wb_AHSnipe.lua"):
        found = glob.glob(os.path.join(wow, "WTF", "Account", "*", "SavedVariables", name))
        if found:
            return os.path.dirname(max(found, key=os.path.getmtime))
    return None


def local_files(sync_dir):
    """{repo path: local path} for everything in the local sync copy."""
    out = {}
    for dirpath, _, names in os.walk(sync_dir):
        for n in names:
            if n.endswith(".tmp"):
                continue
            full = os.path.join(dirpath, n)
            out["sync/" + os.path.relpath(full, sync_dir).replace(os.sep, "/")] = full
    return out


def mine(path, machine):
    """Files this machine may upload: its own facts, TSM prices (PC) and the plan."""
    if path.startswith((f"sync/facts/{machine}/", f"sync/facts/v1.{machine}/")):
        return True
    if path == f"sync/scan/{machine}.json":
        return True
    if path == "sync/tsm/AppData.lua":
        return machine == "pc"
    return path in ("sync/plans/latest.json", "sync/plans/report.txt")


def write_scan(scan, sync_dir, machine):
    """The game's latest scan to sync/scan/<machine>.json, when it's newer. True if written."""
    if not (isinstance(scan, dict) and scan.get("t") and scan.get("items")):
        return False
    path = os.path.join(sync_dir, "scan", f"{machine}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            try:
                if (json.load(fh).get("t") or 0) >= scan["t"]:
                    return False
            except ValueError:
                pass
    keep = {k: scan.get(k) for k in ("t", "machine", "listings", "read", "skipped", "partial", "sample")}
    keep["items"] = {str(i): v for i, v in scan["items"].items()}
    return write_if_changed(path, json.dumps(keep, sort_keys=True, separators=(",", ":")).encode())


# ---------------------------------------------------------------- one run

def installed_copy():
    """Only the installed copy updates itself, never a checkout of the repo."""
    installed = os.path.abspath(HERE).startswith(os.path.abspath(config_dir()))
    return installed or HERE != os.path.dirname(os.path.abspath(__file__))


def run(machine, wow, remote, home, now=None, update_code=True, log=print):
    now = now or time.time()
    sync_dir = os.path.join(home, "sync")
    os.makedirs(sync_dir, exist_ok=True)
    notes = []

    # 1. pull
    remote_files = remote.list()
    pulled = inputs = 0
    for path, sha in remote_files.items():
        if not path.startswith("sync/"):
            continue
        local = os.path.join(sync_dir, *path[len("sync/"):].split("/"))
        if os.path.exists(local) and git_sha(read_bytes(local)) == sha:
            continue
        if mine(path, machine) and path.startswith("sync/facts/") and os.path.exists(local):
            # Our own facts: the local copy is never behind GitHub, only ahead.
            continue
        write_if_changed(local, remote.get(path))
        pulled += 1
        if path.startswith(("sync/facts/", "sync/tsm/", "sync/loop/", "sync/scan/")):
            inputs += 1  # new facts, prices or an agent's experiment: worth a new plan
    if pulled:
        notes.append(f"pulled {pulled} files")

    # Tools update first, before anything here can fail: a half-updated set (a new planner.py
    # with an old factlog.py) used to crash every later run before it reached the update.
    if update_code and installed_copy():
        n = update_from_repo(remote, remote_files, TOOLS_DIR, HERE, only=TOOL_FILES)
        if n:
            notes.append(f"updated {n} tool files (used from the next run)")

    svdir = saved_folder(wow)
    changed = False

    # 2. new facts from the game, and its latest full-market scan (/trader scan)
    if svdir and os.path.exists(os.path.join(svdir, "wb_Trader.lua")):
        saved_path = os.path.join(svdir, "wb_Trader.lua")
        data = luadata.load(saved_path)
        n = factlog.write_facts(factlog.read_saved(saved_path, data), sync_dir)
        if n:
            changed = True
            notes.append(f"{n} new facts")
        if write_scan(data.get("wb_TraderScan"), sync_dir, machine):
            changed = True
            notes.append("new market scan")

    # 3. wb_AHSnipe's history: imported again whenever its saved data changed, since you
    # may still trade with it. The import file is rebuilt whole; its ids are only read offline.
    old = svdir and os.path.join(svdir, "wb_AHSnipe.lua")
    marker = os.path.join(sync_dir, "facts", f"v1.{machine}", "import.jsonl")
    if old and os.path.exists(old) and (not os.path.exists(marker)
                                        or os.path.getmtime(old) > os.path.getmtime(marker)):
        args = ["--machine", machine, old, "--sync", sync_dir, "--now", str(int(now)), "--replace"]
        tsm_saved = os.path.join(svdir, "TradeSkillMaster.lua")
        if os.path.exists(tsm_saved):
            args += ["--tsm", tsm_saved]
        import_v1.main(args)
        changed = True
        notes.append("imported wb_AHSnipe data")

    # 4. TSM region prices
    app = os.path.join(wow, "Interface", "AddOns", "TradeSkillMaster_AppHelper", "AppData.lua")
    if os.path.exists(app) and write_if_changed(os.path.join(sync_dir, "tsm", "AppData.lua"), read_bytes(app)):
        changed = True
        notes.append("new TSM prices")

    # 5. plan
    latest = os.path.join(sync_dir, "plans", "latest.json")
    age_h = None
    if os.path.exists(latest):
        with open(latest, encoding="utf-8") as fh:
            age_h = (now - (json.load(fh).get("built") or 0)) / 3600
    # The agents' files (sync/loop/) changed since the plan was built: replan so the experiment
    # reaches the game, even when an older copy of this script pulled them without counting them.
    if os.path.exists(latest):
        with open(latest, encoding="utf-8") as fh:
            if json.load(fh).get("loop_src") != planner.loop_digest(sync_dir):
                inputs += 1
    planned = False
    if changed or inputs or age_h is None or age_h >= REPLAN_HOURS:
        planned = True
        # TradeSkillMaster.lua (PC only) names items the addons never saw, so their mails get ids.
        names = [os.path.join(svdir, n) for n in ("wb_AHSnipe.lua", "wb_Trader.lua", "TradeSkillMaster.lua")] \
            if svdir else []
        # A backup source of TSM numbers: the old addon's Snapshot.lua, if it's still installed.
        snap = os.path.join(wow, "Interface", "AddOns", "wb_AHSnipe", "Snapshot.lua")
        planner.main(["--sync", sync_dir, "--now", str(int(now)), "--snapshot", snap,
                      "--names", *[p for p in names if os.path.exists(p)]])
        notes.append("new plan")

    # 6. upload this machine's changes
    up = {}
    for path, local in local_files(sync_dir).items():
        if path.startswith("sync/plans/") and not planned:
            continue  # only a run that built a plan uploads it (no back-and-forth between machines)
        if mine(path, machine):
            data = read_bytes(local)
            if remote_files.get(path) != git_sha(data):
                up[path] = data
    if up and getattr(remote, "read_only", False):
        notes.append(f"{len(up)} files not uploaded (no GitHub token)")
    elif up:
        label = datetime.datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M")
        remote.put(up, f"wb_Trader sync from {'PC' if machine == 'pc' else 'Deck'} {label}")
        notes.append(f"uploaded {len(up)} files")

    # 7. install the plan and keep the addon current
    addon = os.path.join(wow, "Interface", "AddOns", "wb_Trader")
    if update_code:
        n = update_from_repo(remote, remote_files, ADDON_DIR, addon, skip=GENERATED)
        if n:
            notes.append(f"updated {n} addon files")

    if os.path.isdir(addon) and os.path.exists(latest):
        with open(latest, encoding="utf-8") as fh:
            plan = planner.int_keys(json.load(fh))
        lua = os.path.join(addon, "Plan.lua.new")
        planner.write_lua(plan, lua)
        if write_if_changed(os.path.join(addon, "Plan.lua"), read_bytes(lua)):
            notes.append(f"installed plan {plan['plan_id']}")
        os.remove(lua)
        write_if_changed(os.path.join(addon, "Machine.lua"),
                         f'-- Which machine this is. Written by the sync.\nwb_Trader_Machine = "{machine}"\n'.encode())
    log(time.strftime("%Y-%m-%d %H:%M ") + (", ".join(notes) if notes else "nothing new"))
    return notes


def update_from_repo(remote, remote_files, prefix, dest, skip=(), only=None):
    """Copy files under prefix in the repo into dest when they differ. Returns how many."""
    if not os.path.isdir(dest):
        return 0  # wb_Trader is only kept up to date where it's installed
    n = 0
    for path, sha in remote_files.items():
        if not path.startswith(prefix) or "/" in path[len(prefix):]:
            continue
        name = path[len(prefix):]
        if name in skip or (only and name not in only):
            continue
        local = os.path.join(dest, name)
        if os.path.exists(local) and git_sha(read_bytes(local)) == sha:
            continue
        write_if_changed(local, remote.get(path))
        n += 1
    return n



def _keyboard():
    """Where to read typing from: stdin if it's a terminal, else the terminal window
    itself (the updater runs us with stdin cut off), else None (Game Mode)."""
    if sys.stdin and sys.stdin.isatty():
        return sys.stdin
    if os.name != "nt":
        try:
            return open("/dev/tty")
        except OSError:
            pass
    return None


def ask_token(path):
    """Ask for the token, check its shape, save it (shown as you paste: Ctrl+V works on Windows)."""
    print("Paste your GitHub token (fine-grained, wb_AHSnipe only, Contents: Read and write), then Enter.")
    kb = _keyboard()
    if kb is None:
        return False
    for _ in range(3):
        try:
            print("Token: ", end="", flush=True)
            line = kb.readline()
            if not line:
                raise EOFError
            tok = line.strip().strip('"')
        except EOFError:
            return False
        if tok.startswith(("github_pat_", "ghp_")) and len(tok) > 30:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(tok)
            return True
        print("That doesn't look like a token (they start with github_pat_). Try again.")
    return False


# ---------------------------------------------------------------- schedule

def install_schedule(machine, wow):
    script = os.path.abspath(__file__)
    if os.name == "nt":
        exe = sys.executable
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        exe = w if os.path.exists(w) else exe
        cmd = f'"{exe}" "{script}" --machine {machine} --wow "{wow}" --quiet --data-upload'
        subprocess.run(["schtasks", "/Create", "/F", "/TN", "wb_Trader sync", "/TR", cmd,
                        "/SC", "MINUTE", "/MO", "15"], check=True)
        # An at-login task needs admin rights; the 15-minute one is enough without it.
        r = subprocess.run(["schtasks", "/Create", "/F", "/TN", "wb_Trader sync at login", "/TR", cmd,
                            "/SC", "ONLOGON"], capture_output=True)
        return "Windows Task Scheduler: every 15 minutes" + (" and at login" if r.returncode == 0 else "")
    unit = os.path.expanduser("~/.config/systemd/user")
    os.makedirs(unit, exist_ok=True)
    with open(os.path.join(unit, "wb-trader-sync.service"), "w") as fh:
        fh.write(f"[Unit]\nDescription=wb_Trader sync\n\n[Service]\nType=oneshot\n"
                 f'ExecStart={sys.executable} {script} --machine {machine} --wow "{wow}" --quiet --data-upload\n')
    with open(os.path.join(unit, "wb-trader-sync.timer"), "w") as fh:
        fh.write("[Unit]\nDescription=wb_Trader sync every 15 minutes\n\n[Timer]\nOnBootSec=2min\n"
                 "OnUnitActiveSec=15min\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "enable", "--now", "wb-trader-sync.timer"], check=True)
    return "systemd user timer: every 15 minutes and 2 minutes after boot"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--machine", required=True, choices=["pc", "deck"])
    ap.add_argument("--wow", required=True, help="the World of Warcraft/_forever_ folder")
    ap.add_argument("--token-file", default=os.path.join(config_dir(), "github-token"))
    ap.add_argument("--home", default=os.path.join(config_dir(), "trader"), help="where the local sync copy lives")
    ap.add_argument("--remote-folder", help="use this folder instead of GitHub (testing)")
    ap.add_argument("--ask", action="store_true", help="ask for the GitHub token if there isn't one")
    ap.add_argument("--install-schedule", action="store_true")
    ap.add_argument("--quiet", action="store_true", help="only write to the log file")
    ap.add_argument("--no-update", action="store_true", help="don't update the addon and tools from the repo")
    ap.add_argument("--data-upload", action="store_true",
                    help="also run upload-data.py (wb_AHSnipe's data to data/<machine>/) if it's beside this")
    a = ap.parse_args(argv)

    os.makedirs(a.home, exist_ok=True)
    logfile = os.path.join(a.home, "sync.log")

    def log(line):
        if not a.quiet:
            print(line)
        lines = []
        if os.path.exists(logfile):
            with open(logfile, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()[-300:]
        lines.append(line)
        with open(logfile, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")

    if a.remote_folder:
        remote = FolderRemote(a.remote_folder)
    else:
        if not os.path.isfile(a.token_file) and a.ask and not ask_token(a.token_file):
            return 2
        token = None
        if os.path.isfile(a.token_file):
            with open(a.token_file) as fh:
                token = fh.read().strip() or None
        if not token:
            log(f"No GitHub token in {a.token_file}: syncing read-only (plan and updates, no uploads)")
        remote = GitHubRemote(token)

    # One sync at a time (the schedule and a button press can overlap).
    lock = os.path.join(a.home, "sync.lock")
    if os.path.exists(lock) and time.time() - os.path.getmtime(lock) < 600:
        log("Another sync is running.")
        return 0
    with open(lock, "w") as fh:
        fh.write(str(os.getpid()))
    try:
        run(a.machine, a.wow, remote, a.home, update_code=not a.no_update, log=log)
    except urllib.error.HTTPError as e:
        log(f"Sync failed: HTTP {e.code} {e.read().decode(errors='replace')[:200]}")
        if e.code in (401, 403, 404):
            log("Check the token: this repo only, Contents: Read and write, not expired.")
        return 1
    except Exception as e:  # network down, a bad file: keep the schedule alive, say what happened
        log(f"Sync failed: {type(e).__name__}: {e}")
        return 1
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass
    up = os.path.join(HERE, "upload-data.py")
    if a.data_upload and os.path.exists(up):
        r = subprocess.run([sys.executable, up, "--machine", a.machine, "--wow", a.wow, "--token-file", a.token_file],
                           capture_output=True, text=True)
        log("Data upload: " + ((r.stdout or r.stderr).strip().splitlines() or ["done"])[-1])
    if a.install_schedule:
        log("Scheduled: " + install_schedule(a.machine, a.wow))
    return 0


if __name__ == "__main__":
    sys.exit(main())
