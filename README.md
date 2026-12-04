# 💼 Fresher Job Bot

Every morning it finds new **fresher** job openings on LinkedIn, Naukri, Indeed, Google Jobs and Glassdoor and sends the links to your **Telegram**.
It runs on GitHub Actions for free, so your laptop can stay off.

## One-time setup (about 10 minutes)

### 1. Create the Telegram bot
1. In Telegram, open **@BotFather**, send `/newbot` and follow the steps.
2. Copy the **token** it gives you (looks like `123456:ABC-xyz...`).
3. Open your new bot and send it any message, e.g. `hi`. **The bot can't message you until you do this.**
4. Get your **chat id**. Open this URL in a browser (put your token in):
   `https://api.telegram.org/bot<TOKEN>/getUpdates`
   and copy the number at `"chat":{"id": 123456789`.

### 2. Put the code on GitHub
1. Create a new repository, e.g. `fresher-job-bot`. A **private** repo works.
2. Upload every file from this folder, **including the `.github` folder**.

### 3. Add the secrets
Repo → **Settings → Secrets and variables → Actions → New repository secret**
| Name | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | token from BotFather |
| `TELEGRAM_CHAT_ID` | your chat id |

### 4. Test it
Repo → **Actions** → *Daily Fresher Job Bot* → **Run workflow**.
The jobs should arrive in Telegram within 2–5 minutes. After that it runs every day at about **8:47 AM IST** on its own.

## Changing what it searches
Edit **`config.yaml`** on GitHub (open it → ✏️ → **Commit changes**):

```yaml
designations:          # job titles
  - UI UX Designer
  - Product Designer
jobs_per_day: 10       # how many jobs per day
sites: [linkedin, naukri, indeed, google, glassdoor]
locations: [Surat, Remote]   # any city, or Remote
hours_old: 48
```

The next run uses the new settings.

**Change the time:** edit the `cron` line in `.github/workflows/job-bot.yml`. The time is in UTC, which is IST minus 5:30. For example, 7:00 PM IST = `"30 13 * * *"`.

## Good to know
- `sent_jobs.json` is the bot's memory of which jobs it already sent, so you never get the same job twice. Don't delete it. If you do, the history resets.
- GitHub's daily schedule can run 5–30 minutes late at busy times. That's normal.
- If one site blocks a request on a given day, the bot skips it and still sends jobs from the other sites. LinkedIn and Naukri sometimes do this.
- To test on your own computer: `pip install -r requirements.txt`, then `DRY_RUN=1 python bot.py`. It prints the messages instead of sending them.
