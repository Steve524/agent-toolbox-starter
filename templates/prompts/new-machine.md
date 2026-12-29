# New machine setup

Use this prompt after cloning the toolbox into a new computer. It is designed for a personal or team toolbox and keeps credentials on the machine.

## Rules

- Do every step you can yourself. Ask the user only for choices, sign-ins, admin approval, or secrets.
- Never print, commit, or paste tokens, login files, private keys, or pairing codes.
- Do not copy login or credential files from another machine.
- Do not stash, reset, force-push, delete user files, or overwrite existing config without a backup.
- Use `python3` on macOS and Linux. Use `python` on Windows.

## 1. Check the machine

Report a short table showing the OS, CPU, Git, Python 3.9+, and the coding harnesses already installed. Install only missing tools. Open each harness once so its config folder exists. Ask which harnesses the user wants to use when more than one is available.

## 2. Get the toolbox ready

Confirm this checkout is clean and has an upstream branch before enabling background sync. If the user has not chosen a machine name, ask for a short name and optional tags such as `home`, `work`, or `laptop`. Add the entry to `machines.json` only after showing the proposed change. Keep private machine details out of the repo.

Preview first, then install.

```sh
python squad.py sync --as <name> --dry-run
python squad.py sync --as <name>
```

If the checkout has local edits or the machine is not in `machines.json`, stop and explain the fix. Never hide local work.

## 3. Enable background sync

Ask whether this machine should sync automatically. If yes, use the default 10-minute schedule or ask for 2, 5, 10, 15, or 30 minutes.

```sh
python squad.py autosync on --every 10
python squad.py status
```

The interval is remembered on this machine. Run `python squad.py autosync off` to remove it. On macOS the job runs as a LaunchAgent so Git can use the login keychain. On Windows it runs in the logged-in user account and can catch up after sleep.

## 4. Verify

Check that `python squad.py status` names the right machine, reports the installed revision as clean and up to date, and shows autosync. Open a fresh harness session and confirm it sees a universal skill and the managed instruction block. Report each step as passed, blocked, or skipped, plus anything the user still needs to sign in to or configure by hand.
