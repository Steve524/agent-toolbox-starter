#!/usr/bin/env python3
"""Sync coding-agent skills and instructions across machines.

    python squad.py sync [--as NAME] [--dry-run]   pull, then install skills + instructions here
    python squad.py status                         show installed revision, autosync, and log health
    python squad.py autosync on|off [--every N]     run sync in the background
    python squad.py new [TEMPLATE] [DEST]           copy a template (no name: list them)

The folder path is the routing. Every folder between skills/ and a skill is a
filter, and all of them must match this machine:

    skills/universal/unslop         every machine, every harness
    skills/claude/foo               Claude Code only
    skills/desktop/foo              only the machine named "desktop"
    skills/work/codex/foo           machines tagged "work", Codex only

A filter is "universal", a harness name, a machine name, a tag, or windows/mac/linux.
instructions/ follows the same rule, with the file name as the last filter.

Standard library only, Python 3.9+, so it runs anywhere git does.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent
OS_TAG = {"win32": "windows", "darwin": "mac"}.get(sys.platform, "linux")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # stops the background task flashing a console on Windows
RESTARTED = "AGENT_TOOLBOX_RESTARTED"  # set on the rerun after a pull changed squad.py

# harness: (folder that means it's installed, global instructions file, skill folders it reads).
# Paths are relative to ~. We install into the first skill folder; the rest are read too,
# so a skill already placed in one of them is not copied again.
# These are the default paths. Custom config directories are outside this table.
HARNESSES = {
    "claude": (".claude", ".claude/CLAUDE.md", [".claude/skills"]),
    "codex": (".codex", ".codex/AGENTS.md", [".agents/skills", ".codex/skills"]),
    "antigravity": (".gemini/antigravity", ".gemini/GEMINI.md",
                    [".gemini/config/skills", ".gemini/antigravity/skills"]),
    "antigravity-cli": (".gemini/antigravity-cli", ".gemini/GEMINI.md",
                        [".gemini/antigravity-cli/skills", ".gemini/config/skills"]),
    "cursor": (".cursor", None, [".cursor/skills"]),
    # After native readers: these harnesses also read shared folders, so they rarely need their own copy.
    "opencode": (".config/opencode", ".config/opencode/AGENTS.md",
                 [".config/opencode/skills", ".claude/skills", ".agents/skills"]),
    "muse": (".config/muse", ".config/muse/AGENTS.md",
             [".config/muse/skills", ".agents/skills", ".claude/skills", ".codex/skills"]),
}


def toolbox_name(repo: Path) -> str:
    name = json.loads((repo / "toolbox.json").read_text(encoding="utf-8")).get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", name):
        sys.exit("toolbox.json name must start with a lowercase letter and use up to 48 lowercase letters, digits, or hyphens")
    if re.fullmatch(r"con|prn|aux|nul|com[0-9]|lpt[0-9]", name):
        sys.exit(f"toolbox.json name '{name}' is reserved on Windows")
    return name


def state_path(home: Path, name: str) -> Path:
    return home / ".agent-toolboxes" / name


def find_skills(repo: Path):
    """Yield (name, folder, filters) for every folder under skills/ that holds a SKILL.md."""
    root = repo / "skills"
    for dirpath, dirs, files in os.walk(root):
        dirs.sort()
        if "SKILL.md" in files:
            folder = Path(dirpath)
            yield folder.name, folder, folder.relative_to(root).parts[:-1]
            dirs.clear()  # a skill's own subfolders are not more skills


def find_instructions(repo: Path):
    """Yield (file, filters) for every instructions/**/*.md, universal.md first."""
    root = repo / "instructions"
    for f in sorted(root.rglob("*.md"), key=lambda p: (p != root / "universal.md", str(p))):
        yield f, f.relative_to(root).parts[:-1] + (f.stem,)


def digest(folder: Path) -> str:
    """Fingerprint of every file and folder in a folder, to tell if a copy changed."""
    h = hashlib.sha256()
    for f in sorted(folder.rglob("*")):
        rel = f.relative_to(folder).as_posix()
        if f.is_dir():
            h.update(hashlib.sha256(rel.encode() + b"/").digest())
        elif f.is_file():
            h.update(hashlib.sha256(rel.encode()).digest())
            h.update(hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


def is_real_dir(p: Path) -> bool:
    """A plain folder: not a symlink and not a Windows junction (the skills CLI makes junctions)."""
    return p.is_dir() and not p.is_symlink() and not getattr(p, "is_junction", lambda: False)()


def make_room(target: Path, expected: str | None, backup_root: Path, home: Path, dry: bool) -> bool:
    """Empty target's spot. Our own untouched copy is deleted; anything else goes to backups. True if backed up."""
    if not os.path.lexists(target):  # lexists also sees dangling links and junctions
        return False
    if expected and is_real_dir(target) and digest(target) == expected:
        if not dry:
            shutil.rmtree(target)
        return False
    if not dry:
        dest = backup_root / target.relative_to(home)
        dest.parent.mkdir(parents=True, exist_ok=True)
        target.rename(dest)  # never fall back to copy-and-delete if Windows has the folder open
    return True


def is_worktree(repo: Path) -> bool:
    """True when repo is a linked git worktree (.git is a file pointing to the main repo)."""
    return (repo / ".git").is_file()


def read_json(path: Path, default=None):
    """Read a JSON file; return default when it is missing or corrupt instead of aborting."""
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return default


def with_block(old: str, body: str, name: str) -> str:
    """old with our marked block replaced (or appended). Everything outside the markers is untouched."""
    start, end = f"<!-- {name}:start -->", f"<!-- {name}:end -->"
    block = f"{start}\n{body.strip()}\n{end}"
    if start in old:
        head, rest = old.split(start, 1)
        if end in rest:
            return head + block + rest.split(end, 1)[1]
    return (old.rstrip() + "\n\n" if old.strip() else "") + block + "\n"


def write_atomic(path: Path, text: str) -> None:
    """Write a temp file, then swap it in, so a crash never leaves half a file.

    resolve() means a symlinked file stays a symlink. Links that point AT this path
    (T3 Code's other Codex homes -> ~/.codex/AGENTS.md) keep working too.
    """
    real = path.resolve()
    real.parent.mkdir(parents=True, exist_ok=True)
    tmp = real.with_name(real.name + ".toolbox-tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, real)


@contextlib.contextmanager
def locked(state: Path):
    """One sync at a time. A lock older than 10 minutes is left over from a crash, so it's taken over."""
    state.mkdir(parents=True, exist_ok=True)
    lock = state / "sync.lock"
    if lock.exists() and time.time() - lock.stat().st_mtime > 600:
        lock.unlink(missing_ok=True)
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        sys.exit(f"another sync is running. If it isn't, remove {lock}")
    try:
        yield
    finally:
        os.close(fd)
        lock.unlink(missing_ok=True)


def git_pull(repo: Path, strict: bool = False) -> None:
    """Fast-forward; background runs stop on failure, manual runs can install local work."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}  # don't ask for a login
    try:
        r = subprocess.run(["git", "-C", str(repo), "pull", "--ff-only", "--quiet"], capture_output=True,
                           text=True, errors="replace", env=env, creationflags=NO_WINDOW, timeout=120)
        err = r.stderr.strip() or "unknown error" if r.returncode else ""
    except (OSError, subprocess.SubprocessError) as e:  # includes the timeout, in case a login prompt hangs anyway
        err = str(e)
    if err:
        if strict:
            sys.exit(f"sync blocked: git pull failed: {err.splitlines()[-1]}")
        print(f"! git pull failed, using the files on disk: {err.splitlines()[-1]}")
    if strict:
        r = subprocess.run(["git", "-C", str(repo), "rev-list", "--count", "@{upstream}..HEAD"],
                           capture_output=True, text=True, creationflags=NO_WINDOW, timeout=15)
        if r.returncode or r.stdout.strip() != "0":
            sys.exit("sync blocked: local commits are not on the upstream branch")


def repo_status(repo: Path) -> dict:
    """Identify the source being installed, including unfinished local work."""
    def git(*args, allow_missing=False):
        result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                                text=True, errors="replace", creationflags=NO_WINDOW, timeout=15)
        if allow_missing and result.returncode == 1:
            return None
        if result.returncode:
            sys.exit(f"sync blocked: {result.stderr.strip() or 'cannot read Git state'}")
        return result.stdout.strip()
    return {
        "dirty": bool(git("status", "--porcelain", "--untracked-files=normal")),
        "revision": git("rev-parse", "--verify", "--quiet", "HEAD", allow_missing=True),
    }


def has_upstream(repo: Path) -> bool:
    result = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "@{upstream}"],
                            capture_output=True, creationflags=NO_WINDOW, timeout=15)
    return result.returncode == 0


class Restart(Exception):
    """The pull changed squad.py, so this run's code is stale. Rerun the new file."""


def sync(home: Path, repo: Path = REPO, machine: str | None = None, dry: bool = False,
         pull: bool = True, background: bool = False, restart: bool = False,
         allow_worktree: bool = False) -> list[str]:
    """Install local files, pulling first when the checkout is clean and tracks a remote."""
    name = toolbox_name(repo)
    state = state_path(home, name)
    if dry:
        return install(home, repo, machine, name, dry=True)
    if not allow_worktree and is_worktree(repo):
        sys.exit(f"sync blocked: {repo} is a linked git worktree. Run sync from the main checkout, "
                 "or pass --allow-worktree if you really want global instructions to point here.")
    with locked(state):
        source = repo_status(repo) if pull else None
        if source is not None:
            if background and source["dirty"]:
                sys.exit("sync blocked: uncommitted files in the source repo; local work left untouched")
            tracked = has_upstream(repo)
            if background and not tracked:
                sys.exit("sync blocked: set a Git upstream before running background sync")
            if tracked and not source["dirty"]:
                script = repo / "squad.py"
                code = script.read_bytes() if script.exists() else b""
                git_pull(repo, strict=background)
                if restart and script.exists() and script.read_bytes() != code:
                    raise Restart  # leaving the lock block releases the lock for the rerun
                if toolbox_name(repo) != name:
                    sys.exit("sync blocked: toolbox.json name changed during pull; keep the installed name stable")
                source = repo_status(repo)
            if background and source["dirty"]:
                sys.exit("sync blocked: source repo changed during pull; local work left untouched")
        changes = install(home, repo, machine, name)
        if source is not None:
            if repo_status(repo) != source:
                sys.exit("source changed during installation; installed revision not recorded, rerun sync")
            source["completed_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            write_atomic(state / "sync.json", json.dumps(source, indent=2) + "\n")
            revision = source["revision"] or "(no commits yet)"
            print(f"installed revision: {revision} ({'local edits' if source['dirty'] else 'clean'})")
        return changes


def install(home: Path, repo: Path, machine: str | None, toolbox: str, dry: bool = False) -> list[str]:
    """Install this repo's skills and instructions into every harness found in home. Returns the changes."""
    state = state_path(home, toolbox)
    machines = json.loads((repo / "machines.json").read_text(encoding="utf-8"))
    aliases = {alias: name for name, config in machines.items() for alias in config.get("aliases", [])}
    machine = aliases.get(machine, machine)
    if machine and machine not in machines:
        sys.exit(f"'{machine}' is not in machines.json. Add it there first. Known: {', '.join(machines)}")
    saved = state / "machine"
    previous = saved.read_text(encoding="utf-8").strip() if saved.exists() else None
    name = aliases.get(machine or previous, machine or previous)
    if name and not dry and (machine or name != previous):
        state.mkdir(parents=True, exist_ok=True)
        saved.write_text(name, encoding="utf-8")
    tags = [*machines.get(name, {}).get("tags", []), OS_TAG]
    me = {"universal", *tags, *([name] if name else []), *machines.get(name, {}).get("aliases", [])}
    known = {"universal", "windows", "mac", "linux", *HARNESSES, *machines, *aliases,
             *(t for m in machines.values() for t in m.get("tags", []))}
    # T3 Code runs Antigravity without ~/.gemini/antigravity, so its tool folder counts too.
    here = [h for h, (marker, _, _) in HARNESSES.items()
            if (home / marker).is_dir()
            or (h == "antigravity" and (home / ".t3/tools/antigravity-acp").is_dir())]

    print(f"{toolbox} | machine: {name or '(unnamed)'} [{', '.join(tags)}] | harnesses: {', '.join(here) or 'none found'}")
    if not here:
        print("! no supported agent folders found. Open your coding agent once, then retry.")
    if name and name not in machines:
        print(f"! saved machine '{name}' is missing from machines.json. Use sync --as to select its replacement.")
    changes: list[str] = []
    report: dict[str, dict[str, list[str]]] = {}  # folder -> what happened -> skill names

    def change(d: str, what: str, skill: str) -> None:
        changes.append(f"{what}: ~/{d}/{skill}")
        report.setdefault(d, {}).setdefault(what, []).append(skill)

    def unknown(where: str, filters) -> bool:
        bad = [f for f in filters if f not in known]
        if bad:
            print(f"! {where}: {', '.join(bad)} is not a harness, machine, or tag, so it's skipped. Typo, or add it to machines.json?")
        return bool(bad)

    # Plan: which skill goes in which folder. Fewest copies that still reach every harness that wants it.
    want: dict[str, dict[str, Path]] = {}
    plan = []
    for skill, folder, filters in find_skills(repo):
        if unknown(f"skills/{'/'.join(filters)}/{skill}", filters):
            continue
        wanting = [h for h in here if all(f in me or f == h for f in filters)]
        placed: list[str] = []
        for h in wanting:
            reads = HARNESSES[h][2]
            if not set(placed) & set(reads):
                placed.append(reads[0])
        for d in placed:
            if skill in want.setdefault(d, {}):
                print(f"! two skills named {skill} want ~/{d}, keeping {want[d][skill].relative_to(repo)}")
            else:
                want[d][skill] = folder
        plan.append((skill, wanting, placed))

    # Apply. installed.json remembers what we put where, so we only ever remove our own things.
    installed_file = state / "installed.json"
    owned: dict[str, dict[str, str]] = read_json(installed_file, {}) if installed_file.exists() else {}
    backup_root = state / "backups" / f"{time.strftime('%Y-%m-%d_%H%M%S')}-{os.getpid()}"
    now: dict[str, dict[str, str]] = {}
    edited: list[str] = []

    for d in sorted(set(owned) | set(want)):
        mine, wanted = owned.get(d, {}), want.get(d, {})
        for skill in sorted(set(mine) - set(wanted)):
            target = home / d / skill
            if os.path.lexists(target):
                change(d, "removed", skill)
                if make_room(target, mine[skill], backup_root, home, dry):
                    change(d, "backed up first", skill)
                    edited.append(f"~/{d}/{skill}")
        for skill, src in sorted(wanted.items()):
            target = home / d / skill
            fresh = digest(src)
            now.setdefault(d, {})[skill] = fresh
            if skill in mine and is_real_dir(target) and digest(target) == fresh:
                continue
            ours = skill in mine and os.path.lexists(target)
            if make_room(target, mine.get(skill), backup_root, home, dry):
                change(d, "backed up first", skill)
                if ours:
                    edited.append(f"~/{d}/{skill}")
            change(d, "updated" if ours else "added", skill)
            if not dry:
                shutil.copytree(src, target)

    for d, happened in report.items():
        print(f"  ~/{d}")
        for what in ("removed", "backed up first", "updated", "added"):
            if what in happened:
                print(f"    {what}: {', '.join(happened[what])}")
    if any("backed up first" in happened for happened in report.values()):
        print(f"  backups {'would go' if dry else 'are'} in {backup_root}")
    for path in edited:
        print(f"! {path} was edited outside this repo. Your version is in the backup; copy it into the repo to keep it.")

    # Same name sitting in another folder a harness reads means that harness sees it twice.
    # A folder symlinked to where we placed it is the same copy, not a duplicate.
    dupes = {(d, skill) for skill, wanting, placed in plan for h in wanting for d in HARNESSES[h][2]
             if d not in placed and os.path.lexists(home / d / skill)
             and os.path.realpath(home / d) not in {os.path.realpath(home / p) for p in placed}
             and skill not in now.get(d, {}) and skill not in owned.get(d, {})}
    for d, skill in sorted(dupes):
        print(f"! ~/{d}/{skill} duplicates a skill from {toolbox}. Review both copies before keeping one.")

    # Instructions: one managed block per file. Harnesses that share a file get it once.
    footer = (f"Machine: `{name or 'unnamed'}` ({', '.join(tags)}). Skills, global instructions, "
              f"and templates are managed by `{repo}`. Edit the source there, then run `python squad.py sync`.")
    docs = [(f, filters) for f, filters in find_instructions(repo)
            if not unknown(f"instructions/{f.relative_to(repo / 'instructions').as_posix()}", filters)]
    files: dict[str, list[str]] = {}
    for h in here:
        if HARNESSES[h][1]:
            files.setdefault(HARNESSES[h][1], []).append(h)
    for rel, sharing in files.items():
        parts = [f.read_text(encoding="utf-8").strip() for f, filters in docs
                 if all(x in me or x in sharing for x in filters)]
        path = home / rel
        old = path.read_text(encoding="utf-8") if path.exists() else ""
        new = with_block(old, "\n\n".join(parts + [footer]), toolbox)
        if new == old:
            continue
        changes.append(f"instructions: ~/{rel}")
        print(f"  ~/{rel}: instructions updated")
        if not dry:
            if old.strip():  # keep the previous version, in case someone edited the block by hand
                saved = backup_root / path.relative_to(home)
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, saved)
            write_atomic(path, new)

    if not dry:
        write_atomic(installed_file, json.dumps(now, indent=2, sort_keys=True))
    return changes


def status(home: Path, repo: Path = REPO) -> dict:
    """Inspect this machine's sync state, repo revision, autosync schedule, and last log without writing."""
    name = toolbox_name(repo)
    state = state_path(home, name)
    saved = state / "machine"
    machine = saved.read_text(encoding="utf-8").strip() if saved.is_file() else None
    machines = read_json(repo / "machines.json", {})
    if isinstance(machines, dict):
        aliases = {alias: m for m, cfg in machines.items()
                   if isinstance(cfg, dict) for alias in cfg.get("aliases", [])}
        machine = aliases.get(machine, machine)
    info = read_json(state / "sync.json", {})
    info = info if isinstance(info, dict) else {}

    def git(*args):
        try:
            r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                               text=True, errors="replace", creationflags=NO_WINDOW, timeout=10)
            return r.stdout.strip() if r.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            return None

    head = git("rev-parse", "HEAD")
    upstream = git("rev-parse", "@{upstream}")
    porcelain = git("status", "--porcelain", "--untracked-files=normal")
    last_log_error = None
    log = state / "sync.log"
    if log.is_file():
        lines = [x.strip() for x in log.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
        for line in reversed(lines):
            if line.startswith(("sync blocked:", "! ", "error:", "Traceback")) or "failed" in line.lower():
                last_log_error = line
                break
    installed, target = info.get("revision"), upstream or head
    return {
        "machine": machine,
        "repo": str(repo),
        "worktree": is_worktree(repo),
        "installed_revision": installed,
        "installed_dirty": info.get("dirty"),
        "completed_at": info.get("completed_at"),
        "head": head,
        "upstream": upstream,
        "repo_dirty": bool(porcelain) if porcelain is not None else None,
        "up_to_date": bool(installed and info.get("dirty") is False and target and installed == target),
        "autosync": (state / "autosync").is_file(),
        "autosync_minutes": read_json(state / "autosync.json", {}).get("interval_minutes", AUTOSYNC_MINUTES),
        "last_log_error": last_log_error,
    }


def format_status(info: dict) -> str:
    """Human-readable summary of status()."""
    short = lambda rev: rev[:7] if rev else "(none)"
    installed = short(info["installed_revision"])
    if info["installed_dirty"] is not None:
        installed += " (local edits)" if info["installed_dirty"] else " (clean)"
    checkout = short(info["head"])
    if info["upstream"] and info["upstream"] != info["head"]:
        checkout += f" (upstream {short(info['upstream'])})"
    if info["repo_dirty"]:
        checkout += " [dirty]"
    lines = [
        f"machine:   {info['machine'] or '(unnamed)'}",
        f"repo:      {info['repo']}{' (worktree)' if info['worktree'] else ''}",
        f"installed: {installed}" + (f" at {info['completed_at']}" if info["completed_at"] else ""),
        f"checkout:  {checkout} | {'up to date' if info['up_to_date'] else 'needs sync'}",
        f"autosync:  {f'every {info["autosync_minutes"]} min' if info['autosync'] else 'off'}",
    ]
    if info["last_log_error"]:
        lines.append(f"last log:  {info['last_log_error']}")
    return "\n".join(lines)


def set_cron(marker: str, line: str | None) -> None:
    """Replace our crontab line (ending in marker) with line, or just remove it."""
    old = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout.splitlines()
    lines = [x for x in old if not x.endswith(marker)]
    if line:
        lines.append(line)
    elif lines == old:
        return  # nothing of ours to remove
    subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n", text=True, check=True, timeout=60)


AUTOSYNC_MINUTES = 10


def autosync(on: bool, home: Path | None = None, repo: Path = REPO, allow_worktree: bool = False,
             every: int | None = None) -> None:
    """Register or remove a background job. A chosen interval is remembered per toolbox."""
    if on and not allow_worktree and is_worktree(repo):
        sys.exit(f"autosync blocked: {repo} is a linked git worktree. Run autosync on from the main checkout, "
                 "or pass --allow-worktree if you really want the scheduler to point here.")
    home = home or Path.home()
    name = toolbox_name(repo)
    state = state_path(home, name)
    schedule = state / "autosync.json"
    saved = read_json(schedule, {})
    if not every and isinstance(saved, dict) and saved.get("chosen"):
        every = saved.get("interval_minutes")
    minutes = every or AUTOSYNC_MINUTES
    if minutes not in (2, 5, 10, 15, 30):
        sys.exit("autosync interval must be 2, 5, 10, 15, or 30 minutes")
    script = str(repo / "squad.py")
    job = f"AgentToolbox-{name}"
    if sys.platform == "win32":
        exe = Path(sys.executable).with_name("pythonw.exe")  # the windowless Python, so nothing pops up
        if not exe.exists():
            print("! no pythonw.exe next to this Python, so the background run may flash a console window")
            exe = Path(sys.executable)
        cmd = (["schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", str(minutes), "/TN", job,
                "/TR", f'"{exe}" "{script}" sync --log'] if on else ["schtasks", "/Delete", "/F", "/TN", job])
        if subprocess.run(cmd).returncode:
            sys.exit("schtasks failed, see the message above")
        if on:
            settings = (f"Set-ScheduledTask -TaskName {job} -Settings "
                        "(New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
                        "-DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew) | Out-Null")
            subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                            "-Command", "$ErrorActionPreference = 'Stop'; " + settings],
                           check=True, creationflags=NO_WINDOW)
    elif sys.platform == "darwin":
        # launchd, not cron: a LaunchAgent runs in the login session, so git can read the keychain.
        label = f"com.agenttoolbox.{name}"
        plist = home / f"Library/LaunchAgents/{label}.plist"
        domain = f"gui/{os.getuid()}"
        subprocess.run(["launchctl", "bootout", domain, str(plist)], capture_output=True)
        if on:
            write_atomic(plist, plistlib.dumps({
                "Label": label, "ProgramArguments": [sys.executable, script, "sync", "--log"],
                "StartInterval": minutes * 60, "RunAtLoad": True}).decode())
            subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True)
        else:
            plist.unlink(missing_ok=True)
        try:
            set_cron(f"# {job}", None)  # older versions used cron here
        except subprocess.TimeoutExpired:
            print(f"! couldn't remove the old cron job (macOS may be asking for permission). "
                  f"Delete the '# {job}' line with `crontab -e`.")
    else:
        command = shlex.join([sys.executable, script, "sync", "--log"]).replace("%", r"\%")
        set_cron(f"# {job}", f"*/{minutes} * * * * {command} # {job}" if on else None)
    if on:
        state.mkdir(parents=True, exist_ok=True)
        (state / "autosync").touch()
        write_atomic(schedule, json.dumps({"interval_minutes": minutes, "chosen": every is not None}) + "\n")
    else:
        (state / "autosync").unlink(missing_ok=True)
        schedule.unlink(missing_ok=True)
    log = state / "sync.log"
    print(f"autosync {f'on, every {minutes} minutes' if on else 'off'}. Last background run: {log}")


def new(template: str | None, dest: str) -> None:
    """Copy templates/<template> into dest. Never overwrites a file that already exists."""
    root = REPO / "templates"
    names = sorted(p.name for p in root.iterdir() if p.is_dir())
    if not template:
        print("templates:", ", ".join(names))
        return
    if template not in names:
        sys.exit(f"no template named '{template}'. Run `python squad.py new` to list them.")
    src = root / template
    for f in sorted(src.rglob("*")):
        if f.is_file():
            out = Path(dest) / f.relative_to(src)
            if out.exists():
                print(f"! {out} already exists, left it alone")
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, out)
            print(f"+ {out}")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="squad", description="Sync coding-agent skills and instructions across machines.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync", help="install skills and instructions on this machine")
    s.add_argument("--as", dest="machine", help="name this machine from machines.json (remembered after the first time)")
    s.add_argument("--dry-run", action="store_true", help="show what would change without pulling or writing")
    s.add_argument("--allow-worktree", action="store_true", help="allow syncing from a linked git worktree")
    s.add_argument("--log", action="store_true", help=argparse.SUPPRESS)  # used by the background job
    sub.add_parser("status", help="show installed revision, checkout state, autosync, and last log error")
    a = sub.add_parser("autosync", help="sync in the background")
    a.add_argument("state", choices=["on", "off"])
    a.add_argument("--every", type=int, choices=[2, 5, 10, 15, 30], metavar="MINUTES",
                   help=f"2, 5, 10, 15, or 30 (default {AUTOSYNC_MINUTES}); this machine remembers it")
    a.add_argument("--allow-worktree", action="store_true", help="allow registering autosync from a linked git worktree")
    n = sub.add_parser("new", help="copy a template (no name lists them)")
    n.add_argument("template", nargs="?")
    n.add_argument("dest", nargs="?", default=".")
    args = p.parse_args(argv)

    home = Path.home()
    restart = not os.environ.get(RESTARTED)  # one restart at most, in case the new file changes itself again

    def rerun() -> int:
        sys.stdout.flush()
        argv_ = sys.argv[1:] if argv is None else argv
        return subprocess.run([sys.executable, str(REPO / "squad.py"), *argv_], creationflags=NO_WINDOW,
                              env={**os.environ, RESTARTED: "1"}).returncode

    if args.cmd == "sync":
        started = time.monotonic()
        if args.log and not args.dry_run:
            state = state_path(home, toolbox_name(REPO))
            state.mkdir(parents=True, exist_ok=True)
            with (state / "sync.log").open("w", encoding="utf-8") as log:
                with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                    print(time.strftime("%Y-%m-%d %H:%M:%S"))
                    try:
                        changes = sync(home, background=True, restart=restart,
                                       allow_worktree=args.allow_worktree)
                    except Restart:
                        changes = None  # the rerun writes its own log once this one is closed
                    except SystemExit as exc:
                        print(exc)
                        raise SystemExit(1) from None
                    if changes is not None:
                        print(f"made {len(changes)} change(s) in {time.monotonic() - started:.1f}s")
            if changes is None:
                sys.exit(rerun())
            return
        try:
            changes = sync(home, machine=args.machine, dry=args.dry_run, restart=restart,
                           allow_worktree=args.allow_worktree)
        except Restart:
            print("squad.py changed in the pull, rerunning the new version")
            sys.exit(rerun())
        print(f"{'would make' if args.dry_run else 'made'} {len(changes)} change(s)")
        print(f"finished in {time.monotonic() - started:.1f}s")
    elif args.cmd == "status":
        print(format_status(status(home)))
    elif args.cmd == "autosync":
        autosync(args.state == "on", allow_worktree=args.allow_worktree, every=args.every)
    else:
        new(args.template, args.dest)


if __name__ == "__main__":
    main()
