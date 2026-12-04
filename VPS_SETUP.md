# Always-on runner — setup (about 15 minutes, one time)

The runner lives on a small rented server that never sleeps. Every 15 seconds it checks live prices and
sends you a Telegram message the moment something needs action:

- 🟢 a buy reaches its entry price — **buy now**
- ⚠️ a buy falls through its stop before you got in — **skip it**
- 💰 an open trade hits its first target — **sell half, move the stop to your entry**
- 🔴 an open trade hits its stop — **get out**
- ✅ a quick trade hits its target — **take profit**

It **never places orders** and never changes your repo. It only watches and messages you. Each
morning at the open it sends **"🟢 Runner live"**. If that doesn't arrive, something is wrong.

> Alerts about *open trades* follow the engine's own book. If you didn't take a trade, ignore its alerts.

---

## 1. Create the server (DigitalOcean)

1. Sign up at **digitalocean.com**.
2. Click **Create → Droplets**.
3. **Region:** New York (closest to the US exchanges).
4. **Image:** Ubuntu, latest **LTS** version.
5. **Size:** Basic, Regular, the **cheapest plan** (the runner is tiny).
6. **Authentication:** choose **Password** and set a strong one. Save it in your password manager.
7. Click **Create Droplet** and wait about a minute.

## 2. Open the server's terminal (in your browser)

On the droplet's page click **Console**. A black terminal window opens, already logged in as `root`.

## 3. Install everything — paste this one line

```
curl -fsSL https://raw.githubusercontent.com/shak977/trading-bot/main/deploy/setup_vps.sh | bash
```

Wait 2–3 minutes. It finishes with **"Almost done. Add your keys"**.

## 4. Add your keys

```
nano /home/trader/trading-bot/.env
```

Replace each `PASTE_...` with your real value:

| Setting | Where to find it |
|---|---|
| `ALPACA_API_KEY` / `ALPACA_SECRET_KEY` | Alpaca dashboard → **Paper** account → API keys (the same ones as on GitHub) |
| `TELEGRAM_BOT_TOKEN` | Telegram → **@BotFather** → `/mybots` → your bot → **API Token** |
| `TELEGRAM_CHAT_ID` | The same chat ID you used on GitHub (repo → Settings → Secrets and variables → Actions → **Variables**) |

Save with **Ctrl+O**, then **Enter**, then exit with **Ctrl+X**. Then start it:

```
systemctl restart trading-runner
```

## 5. Check it's working

```
journalctl -u trading-runner -f
```

You should see `runner starting…` and `watching N items…`. Press **Ctrl+C** to stop watching. That
only stops the log view; the runner keeps going.

When the market is open you'll get **"🟢 Runner live"** on Telegram.

---

## Day to day

- **Nothing to do.** It restarts itself if it crashes, and when the server reboots.
- **It updates itself.** Every 30 minutes it pulls the latest code from GitHub. Anything pushed to the
  repo reaches the server automatically.
- **Pause it:** `systemctl stop trading-runner`. **Resume:** `systemctl start trading-runner`.
- **Re-run the setup** at any time (same one-liner). It updates rather than reinstalls.
