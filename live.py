import requests
import pandas as pd


def _ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def _rsi(s, n=14):
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, 1e-9))


def fetch(symbol="PAXGUSDT", n=300):
    r = requests.get(
        "https://api.binance.com/api/v3/klines",
        params={"symbol": symbol, "interval": "5m", "limit": n},
        timeout=10,
    )
    r.raise_for_status()
    df = pd.DataFrame(r.json()).iloc[:, :5]
    df.columns = ["time", "open", "high", "low", "close"]
    df["time"] = pd.to_datetime(df["time"], unit="ms")
    for c in ["open", "high", "low", "close"]:
        df[c] = df[c].astype(float)
    return df.iloc[:-1].reset_index(drop=True)  # без незакрытой свечи


def get_signal():
    try:
        df = fetch()
    except Exception as e:
        return "Нет связи с источником данных:\n%s" % e

    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    e20, e60, e150 = _ema(c, 20), _ema(c, 60), _ema(c, 150)
    rsi = _rsi(c).iloc[-1]

    body = abs(c.iloc[-1] - o.iloc[-1])
    lower = min(o.iloc[-1], c.iloc[-1]) - l.iloc[-1]
    upper = h.iloc[-1] - max(o.iloc[-1], c.iloc[-1])

    up_trend = e60.iloc[-1] > e150.iloc[-1] and c.iloc[-1] > e60.iloc[-1]
    dn_trend = e60.iloc[-1] < e150.iloc[-1] and c.iloc[-1] < e60.iloc[-1]

    call = (up_trend and l.iloc[-1] <= e20.iloc[-1] < c.iloc[-1]
            and c.iloc[-1] > o.iloc[-1] and lower >= body and rsi < 70)
    put = (dn_trend and h.iloc[-1] >= e20.iloc[-1] > c.iloc[-1]
           and c.iloc[-1] < o.iloc[-1] and upper >= body and rsi > 30)

    t_close = df["time"].iloc[-1] + pd.Timedelta(minutes=5)
    head = "Свеча закрыта: %s UTC\nЦена: %.2f  RSI: %.0f\n" % (
        t_close.strftime("%H:%M"), c.iloc[-1], rsi)

    if call:
        return head + "СИГНАЛ: ВВЕРХ (CALL)\nВход в %s UTC, экспирация 5 мин" % t_close.strftime("%H:%M")
    if put:
        return head + "СИГНАЛ: ВНИЗ (PUT)\nВход в %s UTC, экспирация 5 мин" % t_close.strftime("%H:%M")
    return head + "Сигнала нет. Ждать следующую свечу."
