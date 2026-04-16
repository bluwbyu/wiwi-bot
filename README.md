# wiwi 🥞 - Discord Charge Tracking Bot

A Discord bot for tracking shared expenses between server members, with a two-step payment confirmation flow.

## Features

- `/wiwi charge` — Open a popup to create a charge: title, amount, tag people — supports **equal split** and **custom amounts**
- `/wiwi owed` — View charges you owe (ephemeral — only you can see)
- `/wiwi charges` — View charges you've created for others
- `/wiwi cancel <id>` — Cancel a charge (creator only)
- `/wiwi edit <id> <title> <amount>` — Edit a charge
- `/wiwi config <days>` — Set reminder days before overdue notification (admin only, default 3)

## Splitting modes (in the "Tag people" field)

| Input | Result | Total amount |
|---|---|---|
| `@A @B @C` | Equal split 3 ways | 200 → 66.68, 66.66, 66.66 |
| `@A 100, @B 50, @C 50` | Custom amounts | Must equal 200 exactly |
| `@A 100, @B @C` | Error | Must be all-or-nothing |
| `@A 100, @B 50` but total = 200 | Error | sum != total |

- Equal split: **remainder goes to the first person** (100/3 = 33.34, 33.33, 33.33)
- Custom: bot validates that sum = total (tolerance 0.01)

## Payment flow

```
[creditor: /wiwi charge]
    ↓
Bot posts embed + "💸 Mark as paid" button     (only debtor can press)
    ↓ debtor presses
Status → paid_pending, shows "✅ Confirm" / "❌ Not received" (only creditor can press)
    ↓ creditor presses ✅
Status → confirmed, all buttons disabled
```

## Setup

### 1. Create a bot on Discord Developer Portal
1. Go to https://discord.com/developers/applications → New Application
2. Go to **Bot** tab → Reset Token → copy the token
3. Enable **Privileged Gateway Intents** → check `SERVER MEMBERS INTENT`
4. Go to **OAuth2 → URL Generator**
   - Scopes: `bot`, `applications.commands`
   - Bot Permissions: `Send Messages`, `Embed Links`, `Read Message History`, `Mention Everyone`
   - Open the generated URL → invite bot to your server

### 2. Install and run locally

```bash
cd wiwi-bot
python -m venv .venv
source .venv/bin/activate         # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env
# Edit DISCORD_TOKEN and GUILD_ID

python bot.py
```

Wait for `Logged in as Wiwi#xxxx`, then try `/wiwi charge` in Discord.

## Free deployment options (no local server needed)

### Option A: Railway (recommended — easiest)

1. Push your code to a GitHub repo
2. Go to [railway.app](https://railway.app) → sign in with GitHub
3. **New Project → Deploy from GitHub repo** → select your wiwi-bot repo
4. Go to **Variables** tab and add:
   - `DISCORD_TOKEN` = your bot token
   - `GUILD_ID` = your server ID (optional)
   - `REMINDER_DAYS` = 2
5. Railway auto-detects the `Dockerfile` and deploys
6. Free tier: $5/month credit (enough for a small Discord bot 24/7)

### Option B: Render

1. Push code to GitHub
2. Go to [render.com](https://render.com) → New → **Background Worker**
3. Connect your GitHub repo
4. Settings:
   - Runtime: **Docker**
   - Instance Type: **Free** (spins down after 15 min of no traffic — but since this is a persistent bot, choose **Starter $7/mo** or use the free tier with limitations)
5. Add environment variables: `DISCORD_TOKEN`, `GUILD_ID`, `REMINDER_DAYS`
6. Deploy

> Note: Render's free tier may spin down your bot. For a persistent Discord bot, the Starter plan is more reliable.

### Option C: Fly.io

1. Install flyctl: `brew install flyctl` (or see [fly.io/docs](https://fly.io/docs/getting-started/installing-flyctl/))
2. Run:
   ```bash
   cd wiwi-bot
   fly auth login
   fly launch          # accept defaults, say NO to Postgres/Redis
   fly secrets set DISCORD_TOKEN=your_token_here
   fly secrets set GUILD_ID=your_guild_id
   fly deploy
   ```
3. Free tier: up to 3 shared-cpu-1x VMs with 256MB RAM

### Option D: Oracle Cloud (always free)

1. Create a free Oracle Cloud account at [cloud.oracle.com](https://cloud.oracle.com)
2. Launch an **Always Free** ARM instance (Ampere A1, 1 OCPU, 1GB RAM)
3. SSH in, install Python 3.11+, clone your repo, set up `.env`, and run:
   ```bash
   # Install dependencies
   sudo apt update && sudo apt install python3.11 python3.11-venv -y
   git clone https://github.com/YOUR_USER/wiwi-bot.git
   cd wiwi-bot
   python3.11 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   # Edit .env with your token

   # Run with systemd for auto-restart
   sudo tee /etc/systemd/system/wiwi-bot.service << 'EOF'
   [Unit]
   Description=Wiwi Discord Bot
   After=network.target

   [Service]
   WorkingDirectory=/home/ubuntu/wiwi-bot
   ExecStart=/home/ubuntu/wiwi-bot/.venv/bin/python bot.py
   EnvironmentFile=/home/ubuntu/wiwi-bot/.env
   Restart=always
   User=ubuntu

   [Install]
   WantedBy=multi-user.target
   EOF

   sudo systemctl enable wiwi-bot
   sudo systemctl start wiwi-bot
   ```
4. Truly free forever — best for long-running bots

## Notes / Limitations

- Without `GUILD_ID`, commands sync globally (Discord takes up to ~1 hour). Always set it during development.
- Bot uses persistent views — buttons still work after bot restart.
- Multi-person charges: each debtor gets their own message (for individual status tracking).
- Reminders use a 24h background task loop — timer resets on bot restart (not a precise cron).
- No DMs — everything happens in the channel.
