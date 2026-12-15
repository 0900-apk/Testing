import os
import threading
from datetime import datetime

import pandas as pd
from kivy.app import App
from kivy.clock import Clock
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput
from kivy.uix.scrollview import ScrollView
from kivy.uix.popup import Popup
from kivy.graphics import Color, Line, Rectangle

from backtest import CONFIG, make_demo_data, load_csv, build_signals, simulate


def metric_text(trades, cfg):
    if trades.empty:
        return "Сделок не найдено. Проверьте CSV или параметры стратегии."
    wins = int((trades["result"] == "win").sum())
    losses = int((trades["result"] == "loss").sum())
    ties = int((trades["result"] == "tie").sum())
    decided = wins + losses
    wr = wins / decided if decided else 0.0
    payout = float(cfg["payout"])
    be = 1 / (1 + payout) if payout > 0 else 1.0
    gp = float(trades.loc[trades.pnl > 0, "pnl"].sum())
    gl = float(-trades.loc[trades.pnl < 0, "pnl"].sum())
    pf = gp / gl if gl else float("inf")
    eq = trades["balance"].astype(float).to_numpy()
    peak = __import__("numpy").maximum.accumulate(
        __import__("numpy").r_[float(cfg["start_balance"]), eq]
    )[1:]
    dd = float(((peak - eq) / peak).max()) if len(eq) else 0.0
    exp = float(trades["pnl"].mean())
    final = float(eq[-1])
    return (
        f"Сделок: {len(trades)}   Побед: {wins}   Поражений: {losses}   Ничья: {ties}\n"
        f"Винрейт: {wr:.2%}   Безубыточный: {be:.2%}\n"
        f"Profit Factor: {pf:.2f}   Макс. просадка: {dd:.2%}\n"
        f"Средний P/L на сделку: {exp:.2f}\n"
        f"Баланс: {float(cfg['start_balance']):.2f} → {final:.2f}\n"
        + ("Мало сделок: результат предварительный (менее 300)." if len(trades) < 300
           else "Количество сделок ≥ 300; это не гарантирует устойчивость результата.")
    )


class BalanceChart(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.data = []
        self.bind(pos=self.redraw, size=self.redraw)

    def set_data(self, values):
        self.data = list(values)
        self.redraw()

    def redraw(self, *args):
        self.canvas.after.clear()
        if len(self.data) < 2 or self.width <= 0 or self.height <= 0:
            return
        vals = self.data
        lo, hi = min(vals), max(vals)
        if hi == lo:
            hi = lo + 1
        pad = dp(10)
        x0, y0 = self.x + pad, self.y + pad
        w, h = max(1, self.width - 2 * pad), max(1, self.height - 2 * pad)
        pts = []
        step = w / (len(vals) - 1)
        for i, v in enumerate(vals):
            x = x0 + i * step
            y = y0 + ((v - lo) / (hi - lo)) * h
            pts.extend([x, y])
        with self.canvas.after:
            Color(0.15, 0.75, 0.48, 1)
            Line(points=pts, width=1.5)


class BacktestApp(App):
    def build(self):
        self.title = "Backtest Lab"
        self.selected_csv = None
        self.last_trades = None
        self.cfg = dict(CONFIG)

        root = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(8))
        scroll = ScrollView()
        content = BoxLayout(orientation="vertical", spacing=dp(8), size_hint_y=None)
        content.bind(minimum_height=content.setter("height"))

        header = Label(text="[b]BACKTEST LAB[/b]\nТестирование стратегии на истории",
                       markup=True, font_size="21sp", size_hint_y=None, height=dp(62))
        content.add_widget(header)

        self.file_label = Label(text="Источник: демо-данные", size_hint_y=None, height=dp(32))
        content.add_widget(self.file_label)
        row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(6))
        row.add_widget(self.make_button("Выбрать CSV", self.pick_csv))
        row.add_widget(self.make_button("Сбросить файл", self.clear_csv))
        content.add_widget(row)

        content.add_widget(self.section("Параметры теста"))
        self.inputs = {}
        fields = [
            ("payout", "Выплата (например 0.85)", "0.85"),
            ("expiry_minutes", "Экспирация, минут", "2"),
            ("start_balance", "Начальный баланс", "1000"),
            ("stake_pct", "Ставка от баланса (0.01 = 1%)", "0.01"),
            ("max_daily_loss_pct", "Дневной лимит потерь (0.03 = 3%)", "0.03"),
            ("max_losses_in_row", "Макс. потерь подряд", "4"),
        ]
        for key, hint, default in fields:
            line = BoxLayout(size_hint_y=None, height=dp(43), spacing=dp(6))
            line.add_widget(Label(text=hint, halign="left", size_hint_x=0.68))
            inp = TextInput(text=default, multiline=False, input_filter="float",
                            size_hint_x=0.32, font_size="16sp")
            self.inputs[key] = inp
            line.add_widget(inp)
            content.add_widget(line)

        content.add_widget(self.section("Результаты"))
        self.status = Label(text="Готово к тестированию", size_hint_y=None, height=dp(32))
        content.add_widget(self.status)
        self.metrics = Label(text="Запустите демо-тест или загрузите CSV.",
                             size_hint_y=None, height=dp(130), halign="left", valign="middle")
        self.metrics.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        content.add_widget(self.metrics)

        self.chart = BalanceChart(size_hint_y=None, height=dp(180))
        content.add_widget(self.chart)

        buttons = BoxLayout(size_hint_y=None, height=dp(50), spacing=dp(6))
        buttons.add_widget(self.make_button("Демо-тест", lambda *_: self.start_test(True)))
        buttons.add_widget(self.make_button("Запустить CSV", lambda *_: self.start_test(False)))
        content.add_widget(buttons)
        content.add_widget(self.make_button("Экспорт сделок CSV", self.export_trades))
        content.add_widget(self.make_button("Сигнал XAUUSD (M5)", self.live_signal))
        note = Label(
            text="Только историческое тестирование. Приложение не подключается к брокеру и не совершает сделки.",
            size_hint_y=None, height=dp(54), font_size="12sp", color=(0.75, 0.78, 0.82, 1)
        )
        content.add_widget(note)

        scroll.add_widget(content)
        root.add_widget(scroll)
        return root

    def section(self, text):
        return Label(text=f"[b]{text}[/b]", markup=True, size_hint_y=None,
                     height=dp(34), halign="left")

    def make_button(self, text, callback):
        b = Button(text=text, size_hint_y=None, height=dp(44))
        b.bind(on_release=callback)
        return b

    def pick_csv(self, *_):
        try:
            from plyer import filechooser
            filechooser.open_file(on_selection=self.on_file_selected,
                                  filters=[("CSV files", "*.csv")])
        except Exception as e:
            self.show_popup("Не удалось открыть выбор файла",
                            f"Установите Plyer или введите путь к CSV вручную.\n{e}")

    def on_file_selected(self, selection):
        if selection:
            self.selected_csv = selection[0]
            Clock.schedule_once(lambda dt: self.file_label.setter("text")(
                self.file_label, f"CSV: {os.path.basename(self.selected_csv)}"))

    def clear_csv(self, *_):
        self.selected_csv = None
        self.file_label.text = "Источник: демо-данные"

    def read_config(self):
        cfg = dict(CONFIG)
        converters = {
            "payout": float, "expiry_minutes": int, "start_balance": float,
            "stake_pct": float, "max_daily_loss_pct": float,
            "max_losses_in_row": int,
        }
        for key, widget in self.inputs.items():
            cfg[key] = converters[key](widget.text.strip())
        if not (0 < cfg["payout"] <= 2):
            raise ValueError("Выплата должна быть больше 0 и не более 2.")
        if cfg["expiry_minutes"] < 1:
            raise ValueError("Экспирация должна быть не меньше 1 минуты.")
        if cfg["start_balance"] <= 0 or not (0 < cfg["stake_pct"] <= 1):
            raise ValueError("Баланс должен быть положительным, ставка — от 0 до 1.")
        if not (0 < cfg["max_daily_loss_pct"] <= 1):
            raise ValueError("Дневной лимит должен быть в диапазоне (0, 1].")
        if cfg["max_losses_in_row"] < 1:
            raise ValueError("Лимит серии потерь должен быть не меньше 1.")
        return cfg

    def start_test(self, demo):
        try:
            cfg = self.read_config()
            if not demo and not self.selected_csv:
                self.show_popup("Нет CSV", "Сначала выберите исторический CSV-файл.")
                return
        except Exception as e:
            self.show_popup("Проверьте параметры", str(e))
            return

        self.status.text = "Тестирование выполняется…"
        self.metrics.text = "Обработка исторических данных…"
        threading.Thread(target=self.worker, args=(demo, cfg), daemon=True).start()

    def worker(self, demo, cfg):
        try:
            df = make_demo_data(days=20) if demo else load_csv(self.selected_csv)
            if len(df) < 100:
                raise ValueError("Недостаточно данных: нужно не менее 100 минутных свечей.")
            sig = build_signals(df, cfg)
            trades = simulate(df, sig, cfg)
            if not trades.empty:
                out = os.path.join(self.user_data_dir, "trades_log.csv")
                trades.to_csv(out, index=False)
            Clock.schedule_once(lambda dt: self.show_results(trades, cfg, len(df)))
        except Exception as e:
            Clock.schedule_once(lambda dt, msg=str(e): self.show_error(msg))

    def show_results(self, trades, cfg, bars):
        self.last_trades = trades
        self.cfg = cfg
        self.status.text = f"Готово. Исторических свечей: {bars}"
        self.metrics.text = metric_text(trades, cfg)
        if not trades.empty:
            vals = [float(cfg["start_balance"])] + trades["balance"].astype(float).tolist()
            self.chart.set_data(vals)
        else:
            self.chart.set_data([])

    def show_error(self, message):
        self.status.text = "Ошибка тестирования"
        self.show_popup("Не удалось выполнить тест", message)

    def export_trades(self, *_):
        if self.last_trades is None or self.last_trades.empty:
            self.show_popup("Нет результатов", "Сначала выполните тест, содержащий сделки.")
            return
        path = os.path.join(self.user_data_dir, "trades_export.csv")
        self.last_trades.to_csv(path, index=False)
        self.show_popup("Экспорт готов", f"Файл сохранён:\n{path}")
    def live_signal(self, *_):
        self.status.text = "Загружаю свечи…"
        threading.Thread(target=self.live_worker, daemon=True).start()

    def live_worker(self):
        text = get_signal()
        Clock.schedule_once(lambda dt: self.show_live(text))

    def show_live(self, text):
        self.status.text = "Сигнал обновлён"
        self.metrics.text = text
        self.show_popup("Сигнал", text)
    def show_popup(self, title, message):
        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(10))
        lbl = Label(text=message)
        box.add_widget(lbl)
        btn = Button(text="OK", size_hint_y=None, height=dp(42))
        box.add_widget(btn)
        pop = Popup(title=title, content=box, size_hint=(0.88, 0.48))
        btn.bind(on_release=pop.dismiss)
        pop.open()


if __name__ == "__main__":
    BacktestApp().run()
