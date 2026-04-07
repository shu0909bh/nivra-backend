"""
Stock data service using Finnhub with yfinance as a fallback.
"""
from datetime import datetime, timedelta, timezone

import requests
import yfinance as yf
from django.conf import settings


FINNHUB_BASE_URL = 'https://finnhub.io/api/v1'
DEFAULT_TIMEOUT = 15
REQUESTS_SESSION = requests.Session()
REQUESTS_SESSION.trust_env = False


def _get_finnhub_api_key() -> str:
    return getattr(settings, 'FINNHUB_API_KEY', '').strip()


def _finnhub_get(path: str, params: dict | None = None) -> dict | list:
    api_key = _get_finnhub_api_key()
    if not api_key:
        raise ValueError('FINNHUB_API_KEY is not configured')

    response = REQUESTS_SESSION.get(
        f'{FINNHUB_BASE_URL}{path}',
        params={**(params or {}), 'token': api_key},
        timeout=DEFAULT_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def _period_to_candle_args(period: str) -> tuple[str, int]:
    period_map = {
        '1d': ('5', 2),
        '5d': ('15', 7),
        '1mo': ('60', 35),
        '3mo': ('D', 120),
        '6mo': ('D', 220),
        '1y': ('D', 400),
        '2y': ('W', 800),
        '5y': ('W', 1900),
    }
    return period_map.get(period, ('D', 400))


def _finnhub_history(symbol: str, period: str) -> list:
    resolution, days = _period_to_candle_args(period)
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=days)
    payload = _finnhub_get(
        '/stock/candle',
        {
            'symbol': symbol,
            'resolution': resolution,
            'from': int(start.timestamp()),
            'to': int(now.timestamp()),
        },
    )

    if payload.get('s') != 'ok':
        return []

    records = []
    for idx, ts in enumerate(payload.get('t', [])):
        records.append({
            'date': datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%d'),
            'open': round(float(payload['o'][idx]), 2),
            'high': round(float(payload['h'][idx]), 2),
            'low': round(float(payload['l'][idx]), 2),
            'close': round(float(payload['c'][idx]), 2),
            'volume': int(payload['v'][idx]),
        })
    return records


def _finnhub_profile(symbol: str) -> dict:
    return _finnhub_get('/stock/profile2', {'symbol': symbol})


def _finnhub_metrics(symbol: str) -> dict:
    return _finnhub_get('/stock/metric', {'symbol': symbol, 'metric': 'all'})


def get_quote(symbol: str) -> dict:
    """Get live quote for a symbol."""
    try:
        quote = _finnhub_get('/quote', {'symbol': symbol})
        profile = _finnhub_profile(symbol)
        metrics = _finnhub_metrics(symbol).get('metric', {})

        current = float(quote.get('c') or 0)
        prev = float(quote.get('pc') or 0)
        if current <= 0:
            return {'error': f'No data found for {symbol}'}

        change = float(quote.get('d') or (current - prev))
        change_pct = float(quote.get('dp') or ((change / prev) * 100 if prev else 0))

        return {
            'symbol': symbol.upper(),
            'price': round(current, 2),
            'change': round(change, 2),
            'change_percent': round(change_pct, 2),
            'change_pct': round(change_pct, 2),
            'volume': int(quote.get('v') or 0),
            'high': round(float(quote.get('h') or 0), 2),
            'low': round(float(quote.get('l') or 0), 2),
            'open': round(float(quote.get('o') or 0), 2),
            'prev_close': round(prev, 2),
            'latest_trading_day': datetime.now(timezone.utc).strftime('%Y-%m-%d'),
            'name': profile.get('name') or symbol.upper(),
            'market_cap': profile.get('marketCapitalization'),
            'pe_ratio': metrics.get('peNormalizedAnnual'),
            'fifty_two_week_high': metrics.get('52WeekHigh'),
            'fifty_two_week_low': metrics.get('52WeekLow'),
        }
    except Exception:
        return _get_quote_yfinance(symbol)


def _get_quote_yfinance(symbol: str) -> dict:
    ticker = yf.Ticker(symbol)
    info = ticker.info
    hist = ticker.history(period='2d')

    if hist.empty:
        return {'error': f'No data found for {symbol}'}

    current = float(hist['Close'].iloc[-1])
    prev = float(hist['Close'].iloc[-2]) if len(hist) > 1 else current
    change = current - prev
    change_pct = (change / prev * 100) if prev != 0 else 0

    return {
        'symbol': symbol.upper(),
        'price': round(current, 2),
        'change': round(change, 2),
        'change_percent': round(change_pct, 2),
        'change_pct': round(change_pct, 2),
        'volume': int(hist['Volume'].iloc[-1]),
        'high': round(float(hist['High'].iloc[-1]), 2),
        'low': round(float(hist['Low'].iloc[-1]), 2),
        'open': round(float(hist['Open'].iloc[-1]), 2),
        'prev_close': round(prev, 2),
        'latest_trading_day': hist.index[-1].strftime('%Y-%m-%d'),
        'name': info.get('longName', symbol),
        'market_cap': info.get('marketCap'),
        'pe_ratio': info.get('trailingPE'),
        'fifty_two_week_high': info.get('fiftyTwoWeekHigh'),
        'fifty_two_week_low': info.get('fiftyTwoWeekLow'),
    }


def get_history(symbol: str, period: str = '1y') -> list:
    """Get OHLCV history."""
    try:
        records = _finnhub_history(symbol, period)
        if records:
            return records
    except Exception:
        pass

    try:
        ticker = yf.Ticker(symbol)
        hist = ticker.history(period=period)
        if hist.empty:
            return []
        return [
            {
                'date': date.strftime('%Y-%m-%d'),
                'open': round(float(row['Open']), 2),
                'high': round(float(row['High']), 2),
                'low': round(float(row['Low']), 2),
                'close': round(float(row['Close']), 2),
                'volume': int(row['Volume']),
            }
            for date, row in hist.iterrows()
        ]
    except Exception:
        return []


def get_info(symbol: str) -> dict:
    """Get company fundamentals."""
    try:
        profile = _finnhub_profile(symbol)
        metrics = _finnhub_metrics(symbol).get('metric', {})

        return {
            'symbol': symbol.upper(),
            'name': profile.get('name', ''),
            'sector': profile.get('finnhubIndustry', ''),
            'industry': profile.get('finnhubIndustry', ''),
            'description': '',
            'website': profile.get('weburl', ''),
            'employees': None,
            'market_cap': profile.get('marketCapitalization'),
            'pe_ratio': metrics.get('peNormalizedAnnual'),
            'eps': metrics.get('epsTTM'),
            'dividend_yield': metrics.get('dividendYieldIndicatedAnnual'),
            'beta': metrics.get('beta'),
            'country': profile.get('country', ''),
            'exchange': profile.get('exchange', ''),
            'logo_url': profile.get('logo', ''),
            '52_week_high': metrics.get('52WeekHigh'),
            '52_week_low': metrics.get('52WeekLow'),
            'analyst_target': metrics.get('targetPrice'),
        }
    except Exception:
        return _get_info_yfinance(symbol)


def _get_info_yfinance(symbol: str) -> dict:
    info = yf.Ticker(symbol).info
    return {
        'symbol': symbol.upper(),
        'name': info.get('longName', ''),
        'sector': info.get('sector', ''),
        'industry': info.get('industry', ''),
        'description': info.get('longBusinessSummary', ''),
        'website': info.get('website', ''),
        'employees': info.get('fullTimeEmployees'),
        'market_cap': info.get('marketCap'),
        'pe_ratio': info.get('trailingPE'),
        'eps': info.get('trailingEps'),
        'dividend_yield': info.get('dividendYield'),
        'beta': info.get('beta'),
        'country': info.get('country', ''),
        'exchange': info.get('exchange', ''),
        'logo_url': info.get('logo_url', ''),
        '52_week_high': info.get('fiftyTwoWeekHigh'),
        '52_week_low': info.get('fiftyTwoWeekLow'),
        'analyst_target': info.get('targetMeanPrice'),
    }


def search_symbols(query: str) -> list:
    """Search symbols using Finnhub."""
    try:
        payload = _finnhub_get('/search', {'q': query})
        return [
            {
                'symbol': item.get('symbol', ''),
                'name': item.get('description', item.get('symbol', '')),
                'type': item.get('type', 'EQUITY'),
                'exchange': item.get('mic', ''),
                'region': item.get('mic', ''),
            }
            for item in payload.get('result', [])[:10]
            if item.get('symbol')
        ]
    except Exception:
        try:
            ticker = yf.Ticker(query)
            info = ticker.info
            if info.get('symbol'):
                return [{
                    'symbol': info['symbol'],
                    'name': info.get('longName', info['symbol']),
                    'type': info.get('quoteType', 'EQUITY'),
                    'exchange': info.get('exchange', ''),
                    'region': info.get('exchange', ''),
                }]
        except Exception:
            pass
        return []


def get_movers() -> dict:
    """Get top market movers from a fixed watchlist."""
    symbols = ['AAPL', 'MSFT', 'GOOGL', 'AMZN', 'NVDA', 'META', 'TSLA', 'NFLX', 'AMD', 'INTC']
    quotes = []
    for sym in symbols:
        q = get_quote(sym)
        if 'error' not in q:
            quotes.append(q)

    sorted_by_change = sorted(quotes, key=lambda x: x.get('change_percent', 0), reverse=True)
    return {
        'gainers': sorted_by_change[:3],
        'losers': sorted_by_change[-3:],
        'active': sorted(quotes, key=lambda x: x.get('volume', 0), reverse=True)[:3],
    }
