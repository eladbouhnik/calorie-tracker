# Deployment Guide — Oracle Cloud Free Tier

## What's Running

- **Server:** Oracle Cloud Always Free VM (VM.Standard.E2.1.Micro)
- **OS:** Ubuntu 20.04
- **Python:** 3.11.9 (compiled from source)
- **Process manager:** systemd (auto-restarts on crash, starts on reboot)
- **Cost:** $0 forever

## Server Details

| | |
|---|---|
| IP | `<server-ip>` |
| User | `ubuntu` |
| SSH key | `~/Downloads/ssh-key-2026-05-26.key` |
| Code path | `/home/ubuntu/calorie-tracker` |
| Venv path | `/home/ubuntu/venv` |
| Service name | `bot` |

---

## SSH Into Server

```bash
ssh -i ~/Downloads/ssh-key-2026-05-26.key ubuntu@<server-ip>
```

---

## Managing the Bot

All commands run on the server (SSH in first).

```bash
# View live logs
sudo journalctl -u bot -f

# View last 100 lines
sudo journalctl -u bot -n 100

# Restart bot
sudo systemctl restart bot

# Stop bot
sudo systemctl stop bot

# Start bot
sudo systemctl start bot

# Check status
sudo systemctl status bot
```

---

## Updating the Code (recommended: deploy script)

From your PC (PowerShell), after the branch is pushed to GitHub:

```powershell
setx BOT_SERVER "ubuntu@<server-ip>"     # once
powershell -File scripts\deploy.ps1 -Branch main
```

Or on the server: `bash ~/calorie-tracker/scripts/deploy.sh main`

The script pulls the branch, installs dependencies, runs the tests and
`python -m calorie_tracker_bot.preflight`, restarts the service and checks the
log for "Bot started". If anything fails before the restart, the running bot is
left untouched; it prints the rollback command either way.

Before the first deploy of v0.3, run `supabase/migrations/2026_12_bot_state_and_usda.sql`
in the Supabase SQL editor (preflight fails until you do).

To test a model on meals you already logged (read-only):
`~/venv/bin/python scripts/compare_models.py --limit 20`

## Updating the Code (manual options)

### Option A — Upload from local machine (simple)

Run this on your **local machine** (not SSH):

```bash
scp -i ~/Downloads/ssh-key-2026-05-26.key -r "<path-to-your-checkout>/calorie_tracker_bot" ubuntu@<server-ip>:~/calorie-tracker/
```

Then restart:
```bash
ssh -i ~/Downloads/ssh-key-2026-05-26.key ubuntu@<server-ip> "sudo systemctl restart bot"
```

### Option B — Edit directly on server

```bash
ssh -i ~/Downloads/ssh-key-2026-05-26.key ubuntu@<server-ip>
nano ~/calorie-tracker/calorie_tracker_bot/app.py
sudo systemctl restart bot
sudo journalctl -u bot -f   # verify no errors
```

### Option C — GitHub (recommended for long term)

1. Push changes to GitHub from local machine
2. On server: `cd ~/calorie-tracker && git pull`
3. `sudo systemctl restart bot`

---

## Adding/Updating Dependencies

If you add a package to `requirements.txt`:

```bash
# SSH into server, then:
~/venv/bin/pip install -r ~/calorie-tracker/requirements.txt
sudo systemctl restart bot
```

---

## Updating Environment Variables (.env)

```bash
# SSH into server, then:
nano ~/calorie-tracker/.env
# Edit, save with Ctrl+X → Y → Enter
sudo systemctl restart bot
```

---

## If Bot Crashes / Won't Start

```bash
# Check what went wrong
sudo journalctl -u bot -n 50

# Most common causes:
# - Bad .env value → nano ~/calorie-tracker/.env
# - Syntax error in code → check the traceback in logs
# - Missing dependency → ~/venv/bin/pip install <package>
```

systemd will auto-restart on crash (up to 5 times quickly, then backs off).

---

## If Server Reboots

Bot starts automatically — systemd is configured with `WantedBy=multi-user.target`.
No manual action needed.

---

## SSH Key — Keep Safe

The key file `ssh-key-2026-05-26.key` is the only way to access the server.
- Back it up somewhere safe
- Never commit it to git (already in `.gitignore`)
- If lost: create a new key pair in Oracle Console → Compute → Instances → your instance → Add SSH key

---

## Oracle Cloud Console

oracle.com/cloud → sign in → Compute → Instances → click instance

Useful things in the console:
- **Reboot instance** (if completely stuck)
- **View metrics** (CPU/memory usage)
- **Assign new SSH key** (if you lose your key)
