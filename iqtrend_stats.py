#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Анализатор сделок IQTrend Signals (v2)
Учитывает: частичное закрытие на TP1/TP2/TP3, перенос стопа в БУ и на TP1.
Исправлен парсинг цен для форматов экспорта Telegram без обратных кавычек.
"""

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Optional, Dict, List, Tuple

# ============== НАСТРОЙКИ ==============
DEPOSIT = 1000.0          # Депозит в USDT
RISK_PER_TRADE = 1.0      # Риск на сделку в % от депозита
TP1_CLOSE_PCT = 40        # % позиции, закрываемый на TP1
TP2_CLOSE_PCT = 35        # % позиции, закрываемый на TP2
TP3_CLOSE_PCT = 25        # % позиции, закрываемый на TP3
# =======================================

@dataclass
class Trade:
    key: str
    coin: str
    tf: str
    direction: str
    entry_price: float = 0.0
    stop_price: float = 0.0
    tp1_price: float = 0.0
    tp2_price: float = 0.0
    tp3_price: float = 0.0
    hit_tp1: bool = False
    hit_tp2: bool = False
    hit_tp3: bool = False
    hit_stop: bool = False
    stop_at_be: bool = False      # стоп перенесён в безубыток (после TP1)
    stop_at_tp1: bool = False     # стоп перенесён на TP1 (после TP2)
    entry_date: str = ""
    close_date: str = ""


def flatten_text(msg_text) -> str:
    """Преобразует текст сообщения (может быть списком) в единую строку."""
    if isinstance(msg_text, list):
        parts = []
        for t in msg_text:
            if isinstance(t, dict):
                parts.append(t.get("text", ""))
            else:
                parts.append(str(t))
        return "".join(parts)
    return str(msg_text)


def extract_prices(text: str) -> Dict[str, float]:
    """Извлекает цены входа, стопа, TP1-TP3 из сообщения (с учетом или без кавычек)."""
    prices = {}
    
    # Вход (ловит "Вход: 0.08949" или "▶️ Вход  0.05195")
    m = re.search(r"(?:Вход|Вход:)\s*`?([\d\.,]+)`?", text)
    if m:
        prices["entry"] = float(m.group(1).replace(",", ""))
    
    # Стоп / SL
    m = re.search(r"(?:стоп|SL)\s*`?([\d\.,]+)`?", text, re.IGNORECASE)
    if m:
        prices["stop"] = float(m.group(1).replace(",", ""))
        
    # TP1
    m = re.search(r"TP1\s*`?([\d\.,]+)`?", text)
    if m:
        prices["tp1"] = float(m.group(1).replace(",", ""))
        
    # TP2
    m = re.search(r"TP2\s*`?([\d\.,]+)`?", text)
    if m:
        prices["tp2"] = float(m.group(1).replace(",", ""))
        
    # TP3
    m = re.search(r"TP3\s*`?([\d\.,]+)`?", text)
    if m:
        prices["tp3"] = float(m.group(1).replace(",", ""))
        
    return prices


def parse_coin_tf_dir(text: str) -> Optional[Tuple[str, str, str]]:
    """Парсит монету, таймфрейм и направление из строки."""
    # Формат: · COIN · TF · DIR  или  COIN · TF · DIR
    m = re.search(r"([A-Z0-9]+)\s*·\s*(\d+[mhd])\s*·\s*(BUY|SELL)", text, re.IGNORECASE)
    if m:
        return m.group(1).upper(), m.group(2).lower(), m.group(3).upper()
    return None


def parse_trades(filepath: str) -> List[Trade]:
    """Парсит лог и собирает список уникальных сделок."""
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)

    messages = data.get("messages", [])
    trades: Dict[str, Trade] = {}

    for msg in messages:
        if msg.get("from") != "IQTrend Signals":
            continue
        text = flatten_text(msg.get("text", ""))
        date = msg.get("date", "")

        # --- ВХОД (ИИ-план сработал или просто сигнал с ценами) ---
        if "ИИ-план сработал" in text or ("Вход" in text and "TP1" in text and "стоп" in text):
            parsed = parse_coin_tf_dir(text)
            if not parsed:
                continue
            coin, tf, direction = parsed
            prices = extract_prices(text)
            
            # Пропускаем, если не удалось найти хотя бы вход и стоп
            if "entry" not in prices or "stop" not in prices:
                continue
                
            key = f"{coin}_{tf}_{direction}_{date[:10]}"
            # Если такая сделка уже есть (повторный сигнал в тот же день) — добавим суффикс
            base_key = key
            i = 1
            while key in trades:
                key = f"{base_key}_{i}"
                i += 1

            trades[key] = Trade(
                key=key,
                coin=coin, tf=tf, direction=direction,
                entry_price=prices["entry"],
                stop_price=prices["stop"],
                tp1_price=prices.get("tp1", 0),
                tp2_price=prices.get("tp2", 0),
                tp3_price=prices.get("tp3", 0),
                entry_date=date,
            )

        # --- TP1 ---
        elif "TP1 взят" in text:
            parsed = parse_coin_tf_dir(text)
            if parsed:
                coin, tf, direction = parsed
                key = f"{coin}_{tf}_{direction}_{date[:10]}"
                if key in trades:
                    trades[key].hit_tp1 = True
                    trades[key].stop_at_be = True  # переносим стоп в БУ

        # --- TP2 ---
        elif "TP2 взят" in text:
            parsed = parse_coin_tf_dir(text)
            if parsed:
                coin, tf, direction = parsed
                key = f"{coin}_{tf}_{direction}_{date[:10]}"
                if key in trades:
                    trades[key].hit_tp2 = True
                    trades[key].stop_at_tp1 = True  # стоп на TP1

        # --- TP3 ---
        elif "TP3 взят" in text or "Все цели взяты" in text:
            parsed = parse_coin_tf_dir(text)
            if parsed:
                coin, tf, direction = parsed
                key = f"{coin}_{tf}_{direction}_{date[:10]}"
                if key in trades:
                    trades[key].hit_tp3 = True

        # --- СТОП ---
        elif "Стоп" in text and "🛑" in text:
            parsed = parse_coin_tf_dir(text)
            if parsed:
                coin, tf, direction = parsed
                key = f"{coin}_{tf}_{direction}_{date[:10]}"
                if key in trades:
                    trades[key].hit_stop = True
                    trades[key].close_date = date

    return list(trades.values())


def calc_r(direction: str, entry: float, target: float, stop: float) -> float:
    """Считает R-множитель для цели."""
    risk = abs(entry - stop)
    if risk == 0:
        return 0.0
    if direction == "BUY":
        return (target - entry) / risk
    else:
        return (entry - target) / risk


def calc_pnl(trade: Trade, deposit: float, risk_pct: float,
             tp1_pct: int, tp2_pct: int, tp3_pct: int) -> Dict:
    """
    Считает P&L сделки с учётом частичных закрытий и переноса стопа.
    """
    risk_usd = deposit * risk_pct / 100.0

    r_tp1 = calc_r(trade.direction, trade.entry_price, trade.tp1_price, trade.stop_price)
    r_tp2 = calc_r(trade.direction, trade.entry_price, trade.tp2_price, trade.stop_price)
    r_tp3 = calc_r(trade.direction, trade.entry_price, trade.tp3_price, trade.stop_price)

    pnl_r = 0.0
    outcome = "OPEN"
    closed_parts = []

    # Сценарий 1: стоп до TP1
    if trade.hit_stop and not trade.hit_tp1:
        pnl_r = -1.0
        outcome = "STOP"
        closed_parts.append(("100% стоп", -1.0))

    # Сценарий 2: TP1 + стоп в БУ (не дошли до TP2)
    elif trade.hit_tp1 and not trade.hit_tp2:
        pnl_r += (tp1_pct / 100.0) * r_tp1
        closed_parts.append((f"{tp1_pct}% TP1", r_tp1))
        outcome = "TP1+BE"

    # Сценарий 3: TP1 + TP2 + стоп на TP1
    elif trade.hit_tp1 and trade.hit_tp2 and not trade.hit_tp3:
        pnl_r += (tp1_pct / 100.0) * r_tp1
        pnl_r += (tp2_pct / 100.0) * r_tp2
        closed_parts.append((f"{tp1_pct}% TP1", r_tp1))
        closed_parts.append((f"{tp2_pct}% TP2", r_tp2))
        # Оставшиеся 25% закрылись по TP1 (стоп перенесён на TP1)
        pnl_r += (tp3_pct / 100.0) * r_tp1
        closed_parts.append((f"{tp3_pct}% @TP1 (стоп)", r_tp1))
        outcome = "TP2+SL@TP1"

    # Сценарий 4: все цели взяты
    elif trade.hit_tp3:
        pnl_r += (tp1_pct / 100.0) * r_tp1
        pnl_r += (tp2_pct / 100.0) * r_tp2
        pnl_r += (tp3_pct / 100.0) * r_tp3
        closed_parts.append((f"{tp1_pct}% TP1", r_tp1))
        closed_parts.append((f"{tp2_pct}% TP2", r_tp2))
        closed_parts.append((f"{tp3_pct}% TP3", r_tp3))
        outcome = "TP3"

    pnl_usd = pnl_r * risk_usd

    return {
        "key": trade.key,
        "coin": trade.coin,
        "tf": trade.tf,
        "dir": trade.direction,
        "entry": trade.entry_price,
        "stop": trade.stop_price,
        "tp1": trade.tp1_price,
        "tp2": trade.tp2_price,
        "tp3": trade.tp3_price,
        "outcome": outcome,
        "r_tp1": round(r_tp1, 3),
        "r_tp2": round(r_tp2, 3),
        "r_tp3": round(r_tp3, 3),
        "pnl_r": round(pnl_r, 4),
        "pnl_usd": round(pnl_usd, 2),
        "parts": closed_parts,
    }


def print_report(results: List[Dict], deposit: float, risk_pct: float,
                 tp1_pct: int, tp2_pct: int, tp3_pct: int):
    """Выводит итоговый отчёт."""
    total = len(results)
    if total == 0:
        print("❌ Сделок с корректными ценами не найдено. Проверьте формат файла result.txt")
        return

    outcomes = defaultdict(int)
    total_pnl_r = 0.0
    total_pnl_usd = 0.0
    wins = 0
    losses = 0
    coin_stats = defaultdict(lambda: {"count": 0, "pnl_usd": 0.0, "pnl_r": 0.0})
    tf_stats = defaultdict(lambda: {"count": 0, "pnl_usd": 0.0})
    dir_stats = defaultdict(lambda: {"count": 0, "pnl_usd": 0.0})

    for r in results:
        outcomes[r["outcome"]] += 1
        total_pnl_r += r["pnl_r"]
        total_pnl_usd += r["pnl_usd"]
        coin = r["coin"]
        coin_stats[coin]["count"] += 1
        coin_stats[coin]["pnl_usd"] += r["pnl_usd"]
        coin_stats[coin]["pnl_r"] += r["pnl_r"]
        tf_stats[r["tf"]]["count"] += 1
        tf_stats[r["tf"]]["pnl_usd"] += r["pnl_usd"]
        dir_stats[r["dir"]]["count"] += 1
        dir_stats[r["dir"]]["pnl_usd"] += r["pnl_usd"]
        if r["pnl_usd"] > 0:
            wins += 1
        elif r["pnl_usd"] < 0:
            losses += 1

    winrate = wins / total * 100 if total else 0
    risk_usd = deposit * risk_pct / 100.0

    print("=" * 70)
    print("📈 ОТЧЁТ ПО СДЕЛКАМ IQTREND SIGNALS")
    print("=" * 70)
    print(f"💰 Депозит:            {deposit:.2f} USDT")
    print(f"⚠️  Риск на сделку:     {risk_pct}% = {risk_usd:.2f} USDT")
    print(f"🎯 Закрытие TP1:       {tp1_pct}% позиции")
    print(f"🎯 Закрытие TP2:       {tp2_pct}% позиции")
    print(f"🎯 Закрытие TP3:       {tp3_pct}% позиции")
    print(f"🔄 Стоп → БУ после TP1, стоп → TP1 после TP2")
    print("-" * 70)
    print(f"📊 Всего сделок:       {total}")
    print(f"✅ Прибыльных:         {wins} ({winrate:.1f}%)")
    print(f"❌ Убыточных:          {losses} ({100-winrate:.1f}%)")
    print(f"📈 Итого P&L (R):      {total_pnl_r:+.3f}R")
    print(f"💵 Итого P&L (USD):    {total_pnl_usd:+.2f} USDT")
    print(f"📊 ROI на депозит:     {total_pnl_usd/deposit*100:+.2f}%")
    print("-" * 70)
    print("📋 Распределение по исходам:")
    for outcome, count in sorted(outcomes.items()):
        pct = count / total * 100
        print(f"   • {outcome:15s} : {count:3d} ({pct:5.1f}%)")

    print("-" * 70)
    print("🪙 Статистика по монетам (топ-10 по P&L):")
    print(f"   {'Coin':<8} {'Сделок':>7} {'P&L (R)':>10} {'P&L (USD)':>12}")
    sorted_coins = sorted(coin_stats.items(), key=lambda x: x[1]["pnl_usd"], reverse=True)
    for coin, st in sorted_coins[:10]:
        print(f"   {coin:<8} {st['count']:>7} {st['pnl_r']:>+10.3f} {st['pnl_usd']:>+12.2f}")

    print("-" * 70)
    print("⏱  Статистика по таймфреймам:")
    print(f"   {'TF':<8} {'Сделок':>7} {'P&L (USD)':>12}")
    for tf, st in sorted(tf_stats.items()):
        print(f"   {tf:<8} {st['count']:>7} {st['pnl_usd']:>+12.2f}")

    print("-" * 70)
    print("🧭 Статистика по направлениям:")
    print(f"   {'Dir':<8} {'Сделок':>7} {'P&L (USD)':>12}")
    for d, st in sorted(dir_stats.items()):
        print(f"   {d:<8} {st['count']:>7} {st['pnl_usd']:>+12.2f}")

    print("-" * 70)
    print("📝 Детализация последних 15 сделок:")
    print(f"   {'Coin':<6} {'TF':<4} {'Dir':<5} {'Исход':<14} {'R':>7} {'USD':>9}")
    for r in results[-15:]:
        print(f"   {r['coin']:<6} {r['tf']:<4} {r['dir']:<5} "
              f"{r['outcome']:<14} {r['pnl_r']:>+7.3f} {r['pnl_usd']:>+9.2f}")
    print("=" * 70)


def main():
    import sys
    filepath = sys.argv[1] if len(sys.argv) > 1 else "result.txt"
    
    try:
        trades = parse_trades(filepath)
        print(f"🔍 Найдено сделок с ценами входа: {len(trades)}\n")
        
        results = []
        for t in trades:
            if t.tp1_price == 0 or t.tp2_price == 0 or t.tp3_price == 0:
                continue
            results.append(calc_pnl(
                t, DEPOSIT, RISK_PER_TRADE,
                TP1_CLOSE_PCT, TP2_CLOSE_PCT, TP3_CLOSE_PCT
            ))
            
        print_report(results, DEPOSIT, RISK_PER_TRADE,
                     TP1_CLOSE_PCT, TP2_CLOSE_PCT, TP3_CLOSE_PCT)
    except FileNotFoundError:
        print(f"❌ Файл '{filepath}' не найден. Убедитесь, что он лежит в той же папке.")
    except json.JSONDecodeError:
        print(f"❌ Ошибка чтения JSON в файле '{filepath}'. Возможно, файл поврежден.")


if __name__ == "__main__":
    main()