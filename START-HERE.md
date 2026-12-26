# Nivra

**Stock Price Prediction Using Machine Learning** · React, Django, PostgreSQL 16 and Upstox

## Windows par pehle run karein

Python 3.12 (64-bit), Node.js 24 LTS with npm aur internet chahiye. Standard Windows x64 account se run karein. Pehli baar packages, database binaries aur NSE directory download honge. Local mode mein pehle se PostgreSQL install karna zaroori nahi hai.

1. Dono repositories ko ek hi parent folder mein clone karein. PowerShell mein ye commands chalayein. Agar pehle se dono Nivra checkouts hain, dobara clone karne ki zaroorat nahi hai.

```powershell
git clone https://github.com/shu0909bh/stock-backend.git nivra-backend
git clone https://github.com/shu0909bh/stock-frontend.git nivra-frontend
cd nivra-backend
```

2. VS Code mein **File → Open Folder** se `nivra-backend` kholein. Yahan `start.py` aur `manage.py` ek saath dikhne chahiye. `nivra-frontend` iske bagal mein hona chahiye.
3. **Terminal → New Terminal** kholein. Upstox ka access token hai toh ye command chalayein.

```powershell
py -3.12 start.py --upstox
```

4. Hidden prompt mein sirf token ki value paste karke Enter dabayein. Text screen par nahi dikhega. API key, secret, password ya `Bearer` prefix mat daalein. Token local `nivra-backend/.env` mein plain text mein save hota hai. Use chat, screenshots, Git ya frontend mein share mat karein.
5. Browser mein [Nivra](http://127.0.0.1:5181/) khulega. Footer se **Data connections → Test Upstox access** select karein. Ye RELIANCE ka ek quote check karta hai. Price kitni purani hai, uske liye Terminal par time aur source dekhein.
6. Server chalane ke liye terminal open rakhein. Stop karne ke liye **Ctrl+C** use karein.

### Agli baar ya token ke bina

```powershell
py -3.12 start.py
```

VS Code mein **Ctrl+Shift+B** ya Windows mein **Start-Nivra.cmd** par double-click bhi kar sakte hain. Saved token automatically use hoga. Naya token set karne ke liye pehle stop karein, phir `--upstox` ke saath restart karein. Token hatane ke liye server band karke backend ki `.env` mein `UPSTOX_ACCESS_TOKEN=` blank rakhein.

## Try this first

- **Ctrl+K** ya **/** dabayein aur INFY search karein. Chart par mouse, touch ya arrow keys use karein. 1D par 1, 5 aur 15 minute candles milenge jab provider available ho. Baaki ranges daily data dikhati hain. Fullscreen se bahar aane ke liye Esc dabayein.
- **Compare** mein 2 se 4 stocks ki common dates par percentage returns check karein. **Backtest** mein starting capital, moving averages, duration aur trading cost badal sakte hain.
- **ML forecast** mein 1, 5 aur 20 sessions ke estimates ke saath model aur unchanged-price baseline ki historical error compare karein. Ye estimated closes hain. In par trade ki guarantee nahi hai.
- Star se watchlist banayein. Guest list aur chart marks browser mein save hote hain. Account wali watchlist alag hai aur PostgreSQL mein save hoti hai. Refresh par sign-in dobara karna hota hai.
- **Set alert** ke liye sign in karein. Threshold match hone par ek baar in-app alert dikhega. Check har minute tab visible hone par ya **Check now** se hota hai. Tab band hone par monitoring, email ya SMS nahi hai.

## Market data

Upstox is the default provider. A [read-only Analytics Token](https://upstox.com/developer/api-documentation/analytics-token/) supports market quotes and history. This project submits no orders. It never requests a trading PIN, password or OTP. Do not reuse another project's database URL.

The visible dashboard polls quote snapshots approximately every 8 seconds with a token. A **Live** badge requires a matching trade within 45 seconds during the regular session window. The chart refreshes intraday candles approximately every 30 seconds. Daily bars are handled separately. After hours, check the last trade date and completed close. Delayed, cached and missing prices are labelled. There is no simulated price fallback.

Without a token, historical access depends on the provider. As an alternative, set `HISTORY_PROVIDER=yahoo` in `nivra-backend/.env` and restart. This changes daily history only. Yahoo Finance access is unofficial and may be rate limited. The NSE symbol directory and intraday view still use Upstox. Switching sources keeps existing daily rows separate. Change back with `HISTORY_PROVIDER=upstox`.

This package is for private local use. [Upstox API usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/) bars sharing its market data with third parties. Use a provider with public display rights for a public site. Keep private keys out of hosting builds.

## Database and checks

The launcher starts a dedicated local PostgreSQL 16 cluster on 127.0.0.1 port 55491 and creates the nivra database. Its files and generated password live under `.nivra-local`. Stop the launcher before backing up the whole directory. Keep it and the backend .env private. Deleting or overwriting that directory loses local accounts, history and alerts. The launcher leaves existing projects and PostgreSQL services alone. There is no import from previous databases.

To use your own **separate, empty** PostgreSQL database, add its PostgreSQL connection URL to `DATABASE_URL` in `nivra-backend/.env` and explicitly run `py -3.12 start.py --configured-db` each time. This applies migrations to that database. The normal launcher ignores external database URLs.

Stop the normal server before the full local self-test.

```powershell
py -3.12 start.py --check
```

The check starts PostgreSQL, migrates Django, checks both servers, runs backend tests in a temporary test database, builds React and exits. Provider tests use isolated fixtures. A pass does not verify a personal token.

## Troubleshooting

| Problem | What to check |
| --- | --- |
| Cannot open start.py | Run `Test-Path .\start.py`. If False, use `Get-ChildItem -Recurse -Filter start.py` and open the backend folder containing start.py and manage.py. |
| npm or Python missing | Check `py -3.12 -V`, `node -v` and `npm.cmd -v` in a fresh VS Code terminal. |
| Port busy | Stop the earlier Nivra terminal. The frontend uses 5181, Django uses 8011, and the local database uses 55491. |
| NSE download failed | Check internet access to assets.upstox.com and retry. Existing symbols remain when a refresh fails. |
| Quote rejected | Stop and rerun with `--upstox` to replace an expired token. Use the in-app check. |
| No estimate | The model needs 200 completed closes and recent, usable history. Some newly listed stocks have fewer sessions. |
| Backend status | Open [health](http://127.0.0.1:8011/api/health/) while Nivra is running. |
