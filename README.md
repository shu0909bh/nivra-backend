# Nivra · Stock Price Prediction Using Machine Learning

Django REST API for Indian stock research. Nivra combines NSE market data from Upstox with PostgreSQL price history, forecasts, strategy backtests, watchlists and personal price alerts.

## Run Nivra locally

Clone the [React frontend](https://github.com/shu0909bh/nivra-frontend) next to this repository. With Python 3.12 and Node.js 24 installed, run these commands in a fresh Windows PowerShell folder.

```powershell
git clone https://github.com/shu0909bh/nivra-backend.git nivra-backend
git clone https://github.com/shu0909bh/nivra-frontend.git nivra-frontend
cd nivra-backend
py -3.12 start.py
```

Open [Nivra on port 5181](http://127.0.0.1:5181/). The launcher sets up a separate local PostgreSQL 16 database and starts both apps. While the app is stopped, use `py -3.12 start.py --upstox` to enter a private token at a hidden prompt. See [the full local guide](START-HERE.md) for testing and troubleshooting.

The Django module retains the name `stock_oracle` for compatibility. The service handles research and does not place trades.

## API

| Route | Purpose |
| --- | --- |
| GET /api/health/ | PostgreSQL connection and directory size, configured providers and notices |
| POST /api/stocks/upstox/ | Check the server's private quote access locally |
| GET /api/stocks/search/?q=infosys | Search current NSE cash equities |
| GET /api/stocks/history/INFY/?period=1y | OHLCV, indicators and quote with source and date |
| GET /api/stocks/quotes/?symbols=INFY,TCS | Batched quotes for up to 16 symbols |
| GET /api/stocks/minutes/INFY/?minutes=5 | Latest available session from Upstox |
| GET /api/predict/INFY/?horizon=5 | Ridge regression forecast for 1, 5 or 20 trading sessions |
| GET /api/stocks/compare/?symbols=INFY,TCS&period=63 | Rebased price returns over common trading dates |
| GET /api/stocks/backtest/INFY/?fast=10&slow=30&cost=10&capital=100000&sessions=126 | SMA strategy simulation |
| GET /api/stocks/csv/INFY/ | Download daily prices in INR |
| POST /api/auth/register/ and /api/auth/login/ | Local account creation and JWT login |
| POST or DELETE /api/auth/watchlist/ | Change an authenticated user's watchlist |
| GET or POST /api/stocks/alerts/ | List and create personal alerts |
| POST /api/stocks/alerts/check/ and DELETE /api/stocks/alerts/{id}/ | Evaluate or delete alerts owned by the caller |

## Interpretation

Daily candles are stored by instrument, session date and source. Corrections upsert matching dates. Older rows remain in PostgreSQL. Daily analysis uses up to 500 completed sessions. Minute candles and quotes have short cache lifetimes. Session dates use Asia/Kolkata.

The model estimates log returns using a separate ridge regression for each horizon. The latest 60 historical origins are tested in time order, with only labels available at each origin. MAPE measures the mean absolute percentage deviation from actual closes. Compare against the unchanged-close baseline. Errors at longer horizons overlap. News, dividends, splits and missing sessions can affect results.

The backtest applies a moving-average decision from the previous close at the next available open. It assumes fractional shares, full allocation or cash, and a user-defined cost in basis points for each entry or exit. Open holdings are marked to the final close. No forced liquidation fee, tax model, dividend reinvestment or order placement is included.

## Hosted access

Members register at POST /api/auth/signup/ with username, email, password and password2. Login accepts the username or email. This route never provisions privileged accounts. The owner manages member access from /api/auth/admin/. Watchlists and price thresholds belong to the authenticated account.

GET /api/research/summary/ provides the dated research collection. The history, comparison, forecast, accuracy and backtest routes under /api/research/ use the [archive](stocks/archive/README.md) exclusively. Members can test thresholds against the historical close. Walk-forward validation reports actual held-out closes, not a track record of live calls. Visitor CSV files remain in browser memory.

 Hosted broker routes require the single provisioned owner. On Render set APP_ENV=production, DEBUG=False, NIVRA_PRIVATE_MODE=true, NIVRA_BOOTSTRAP=1, DATABASE_URL, NIVRA_DJANGO_KEY and a long random NIVRA_SETUP_CODE. Keep all secrets in backend environment settings. Start Gunicorn from the project root so it reads gunicorn.conf.py. The startup hook applies migrations, collects static files and refreshes the NSE symbol catalogue.

For first-time owner provisioning, open /#setup on the frontend. Enter the private setup code from Render and choose a unique password. Owner provisioning automatically closes after the first successful setup. Remove the setup code from Render after enrolment. Configure UPSTOX_ACCESS_TOKEN only in Render for private quote polling. Without it the terminal attempts historical access only. Never put broker credentials in a frontend build.
