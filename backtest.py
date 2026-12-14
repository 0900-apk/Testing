"""
Бэктестер стратегии бинарных опционов (M1, экспирация 1-2 мин).
ТОЛЬКО тест на истории / демо. Реальных ставок не делает.

Стратегия:
  - Тренд на M5: close > EMA20 > EMA50 (покупки) или наоборот (продажи).
    Используется последняя ЗАКРЫТАЯ M5-свеча (без заглядывания в будущее).
  - Вход на M1: откат к EMA20 + свеча-подтверждение (пин-бар / поглощение).
  - Фильтр RSI(14): не покупать при RSI > 70, не продавать при RSI < 30.

Запуск:
  pip install pandas numpy
  python backtest.py --demo                    # синтетические данные
  python backtest.py --csv data.csv            # ваши данные
  python backtest.py --csv data.csv --config config.json

Формат CSV: колонки time, open, high, low, close (минутные свечи).
"""
import argparse
import json

import numpy as np
import pandas as pd

CONFIG = {
    "payout": 0.85,            # выплата при выигрыше
    "expiry_minutes": 2,       # экспирация в минутах (=свечах M1)
    "start_balance": 1000.0,
    "stake_pct": 0.01,         # ставка = 1% текущего баланса
    "max_daily_loss_pct": 0.03,  # дневной лимит потерь
    "max_losses_in_row": 4,    # стоп на день после N проигрышей подряд
    "rsi_period": 14,
    "rsi_overbought": 70,
    "rsi_oversold": 30,
    "ema_fast": 20,
    "ema_slow": 50,
    "touch_tolerance": 0.0002,  # допуск касания EMA20 (доля цены)
    "trades_csv": "trades_log.csv",
}


# ---------- индикаторы ----------
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(s, n=14):
    d = s.diff()
    gain = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    loss = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100)


# ---------- данные ----------
def load_csv(path):
    df = pd.read_csv(path, parse_dates=["time"]).set_index("time").sort_index()
    return df[["open", "high", "low", "close"]].astype(float)


def make_demo_data(days=20, seed=42):
    """Случайное блуждание с режимами дрейфа (только для проверки кода)."""
    rng = np.random.default_rng(seed)
    n = days * 24 * 60
    drift = np.repeat(rng.normal(0, 2e-6, n // 240 + 1), 240)[:n]
    close = 1.1 * np.exp(np.cumsum(drift + rng.normal(0, 1.2e-4, n)))
    idx = pd.date_range("2026-01-05", periods=n, freq="1min")
    c = pd.Series(close, index=idx)
    o = c.shift(1).fillna(c.iloc[0])
    spread = np.abs(rng.normal(0, 6e-5, n))
    return pd.DataFrame({
        "open": o, "close": c,
        "high": np.maximum(o, c) + spread,
        "low": np.minimum(o, c) - spread,
    })


# ---------- сигналы ----------
def build_signals(df, cfg):
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]

    # Тренд на M5, сдвиг на 1 бар = только закрытые свечи
    m5 = c.resample("5min", label="left", closed="left").last().dropna()
    m5_f, m5_s = ema(m5, cfg["ema_fast"]), ema(m5, cfg["ema_slow"])
    up = ((m5 > m5_f) & (m5_f > m5_s)).shift(1)
    down = ((m5 < m5_f) & (m5_f < m5_s)).shift(1)
    up = up.reindex(df.index, method="ffill").fillna(False).astype(bool)
    down = down.reindex(df.index, method="ffill").fillna(False).astype(bool)

    e20 = ema(c, cfg["ema_fast"])
    r = rsi(c, cfg["rsi_period"])
    tol = cfg["touch_tolerance"]

    body = (c - o).abs()
    rng_ = (h - l).replace(0, np.nan)
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l

    bull_pin = (lower >= 2 * body) & (lower >= 0.6 * rng_)
    bear_pin = (upper >= 2 * body) & (upper >= 0.6 * rng_)
    bull_eng = (c > o) & (c.shift() < o.shift()) & (c >= o.shift()) & (o <= c.shift())
    bear_eng = (c < o) & (c.shift() > o.shift()) & (c <= o.shift()) & (o >= c.shift())

    buy = (up & (l <= e20 * (1 + tol)) & (c > e20)
           & (bull_pin | bull_eng) & (r < cfg["rsi_overbought"]))
    sell = (down & (h >= e20 * (1 - tol)) & (c < e20)
            & (bear_pin | bear_eng) & (r > cfg["rsi_oversold"]))

    sig = pd.Series(0, index=df.index)
    sig[buy.fillna(False)] = 1
    sig[sell.fillna(False)] = -1
    return sig


# ---------- симуляция ----------
def simulate(df, sig, cfg):
    closes = df["close"].values
    times = df.index
    exp = cfg["expiry_minutes"]
    balance = cfg["start_balance"]
    trades = []
    next_free = 0
    cur_day, day_start, day_losses_row, day_pnl = None, balance, 0, 0.0

    for i in np.flatnonzero(sig.values != 0):
        if i < next_free or i + exp >= len(df):
            continue
        day = times[i].date()
        if day != cur_day:  # новый день: сброс лимитов
            cur_day, day_start, day_losses_row, day_pnl = day, balance, 0, 0.0
        if day_pnl <= -cfg["max_daily_loss_pct"] * day_start:
            continue
        if day_losses_row >= cfg["max_losses_in_row"]:
            continue

        direction = int(sig.values[i])
        stake = balance * cfg["stake_pct"]
        diff = (closes[i + exp] - closes[i]) * direction
        if diff > 0:
            pnl, res = stake * cfg["payout"], "win"
            day_losses_row = 0
        elif diff < 0:
            pnl, res = -stake, "loss"
            day_losses_row += 1
        else:
            pnl, res = 0.0, "tie"
        balance += pnl
        day_pnl += pnl
        next_free = i + exp  # одна сделка за раз
        trades.append({
            "time": times[i], "side": "CALL" if direction > 0 else "PUT",
            "entry": closes[i], "exit": closes[i + exp],
            "stake": round(stake, 2), "result": res,
            "pnl": round(pnl, 2), "balance": round(balance, 2),
        })
    return pd.DataFrame(trades)


# ---------- отчёт ----------
def report(tr, cfg):
    if tr.empty:
        print("Сделок нет: сигналов не найдено.")
        return
    wins = (tr["result"] == "win").sum()
    losses = (tr["result"] == "loss").sum()
    decided = wins + losses
    winrate = wins / decided if decided else 0
    gross_win = tr.loc[tr.pnl > 0, "pnl"].sum()
    gross_loss = -tr.loc[tr.pnl < 0, "pnl"].sum()
    pf = gross_win / gross_loss if gross_loss else float("inf")
    eq = tr["balance"]
    peak = np.maximum.accumulate(np.r_[cfg["start_balance"], eq.values])[1:]
    max_dd = ((peak - eq.values) / peak).max()
    streak = best = 0
    for r in tr["result"]:
        streak = streak + 1 if r == "loss" else 0
        best = max(best, streak)
    breakeven = 1 / (1 + cfg["payout"])

    print("=" * 40)
    print(f"Сделок:               {len(tr)}")
    print(f"Винрейт:              {winrate:.1%}")
    print(f"Безубыточный винрейт: {breakeven:.1%}")
    print(f"Профит-фактор:        {pf:.2f}")
    print(f"Макс. просадка:       {max_dd:.1%}")
    print(f"Макс. серия потерь:   {best}")
    print(f"Баланс: {cfg['start_balance']:.2f} -> {eq.iloc[-1]:.2f}")
    print("=" * 40)
    if len(tr) < 300:
        print("Мало сделок (<300): результат статистически ненадёжен.")
    if winrate <= breakeven:
        print("Винрейт ниже безубыточного: стратегия убыточна.")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--csv")
    p.add_argument("--demo", action="store_true")
    p.add_argument("--config")
    a = p.parse_args()

    cfg = dict(CONFIG)
    if a.config:
        with open(a.config, encoding="utf-8") as f:
            cfg.update(json.load(f))

    if a.demo:
        df = make_demo_data()
        print("Демо: синтетические данные (случайное блуждание).")
    elif a.csv:
        df = load_csv(a.csv)
    else:
        p.error("укажите --csv FILE или --demo")

    sig = build_signals(df, cfg)
    tr = simulate(df, sig, cfg)
    tr.to_csv(cfg["trades_csv"], index=False)
    report(tr, cfg)


if __name__ == "__main__":
    main()
