#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
IQTrend Dashboard v10 — автопарсинг всех messages*.html
Автоматически находит: messages.html, messages2.html, messages3.html, messages4.html ...
"""

import re
from pathlib import Path
from dataclasses import dataclass
from typing import Optional, Dict, List
from datetime import datetime

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

# ================= НАСТРОЙКИ =================
DEFAULT_DEPOSIT = 1000.0
DEFAULT_RISK = 1.0
DEFAULT_TP1_PCT = 40
DEFAULT_TP2_PCT = 35
DEFAULT_TP3_PCT = 25
DEFAULT_COMM = 0.06

MONTHS = {
    "January": 1, "February": 2, "March": 3, "April": 4,
    "May": 5, "June": 6, "July": 7, "August": 8,
    "September": 9, "October": 10, "November": 11, "December": 12,
}

# ================= МОДЕЛЬ =================
@dataclass
class Trade:
    id: str
    coin: str
    tf: str
    direction: str
    entry: float = 0.0
    stop: float = 0.0
    tp1: float = 0.0
    tp2: float = 0.0
    tp3: float = 0.0
    hit_tp1: bool = False
    hit_tp2: bool = False
    hit_tp3: bool = False
    hit_stop: bool = False
    entry_dt: Optional[datetime] = None
    close_dt: Optional[datetime] = None

# ================= ПОИСК ФАЙЛОВ =================
def find_message_files() -> List[Path]:
    """
    Находит все файлы messages*.html в текущей папке.
    Сортирует по "естественному" порядку:
    messages.html → messages2.html → messages3.html → ...
    """
    cwd = Path(".")
    # Ищем все файлы по маске
    candidates = list(cwd.glob("messages*.html"))
    
    if not candidates:
        return []
    
    # Функция для сортировки: messages.html = 0, messages2.html = 2, messages10.html = 10
    def sort_key(p: Path) -> int:
        stem = p.stem  # "messages", "messages2", "messages10"
        if stem == "messages":
            return 0
        m = re.match(r"messages(\d+)", stem)
        if m:
            return int(m.group(1))
        return 9999
    
    candidates.sort(key=sort_key)
    return candidates

# ================= ПАРСЕР ОДНОГО ФАЙЛА =================
def parse_one_html(filepath: Path) -> List[tuple]:
    """
    Парсит один HTML файл. Возвращает список (datetime, text) блоков.
    """
    with open(filepath, "r", encoding="utf-8") as f:
        html = f.read()
    
    text = re.sub(r"<[^>]+>", "\n", html)
    text = re.sub(r"[ \t]+", " ", text)
    
    lines = text.split("\n")
    blocks = []
    
    current_date = None
    current_time = None
    current_lines = []
    
    date_re = re.compile(r"^(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})$")
    time_re = re.compile(r"^(\d{1,2}:\d{2})$")
    
    def save_block():
        nonlocal current_lines
        if current_date and current_time and current_lines:
            full_text = " ".join(current_lines)
            h, m = map(int, current_time.split(":"))
            dt = current_date.replace(hour=h, minute=m)
            blocks.append((dt, full_text))
        current_lines = []
    
    for line in lines:
        line = line.strip()
        if not line:
            continue
        
        dm = date_re.match(line)
        if dm:
            save_block()
            day, month_name, year = int(dm.group(1)), dm.group(2), int(dm.group(3))
            current_date = datetime(year, MONTHS.get(month_name, 1), day)
            current_time = None
            continue
        
        tm = time_re.match(line)
        if tm:
            save_block()
            current_time = tm.group(1)
            continue
        
        # Пропускаем служебные строки
        if line in ["М", "I", "Максим", "IQTrend Signals", "Exported Data"]:
            continue
        if line.startswith("|") or line.startswith("---"):
            continue
        if "Открыть график" in line or "Открыть скринер" in line:
            continue
        if "Открыть IQTrend Terminal" in line or "Открыть терминал" in line:
            continue
        if "Сопровождение" in line or "Поделиться" in line:
            continue
        if "Стоп в безубытке" in line or "Не присылать" in line:
            continue
        if "app.iqtrend.com" in line:
            continue
        if "Крутить колесо" in line or "Продлить PRO" in line:
            continue
        if "…и ещё" in line or "Терминал" in line:
            continue
        if "Не финансовый совет" in line:
            continue
        
        if current_time:
            current_lines.append(line)
    
    save_block()
    return blocks

# ================= ПАРСЕР ВСЕХ ФАЙЛОВ =================
def parse_all_files(filepaths: List[Path]) -> List[Trade]:
    """Парсит все HTML файлы и возвращает список сделок"""
    all_blocks = []
    
    for fp in filepaths:
        blocks = parse_one_html(fp)
        all_blocks.extend(blocks)
    
    # Сортируем по дате/времени (важно при склейке нескольких файлов)
    all_blocks.sort(key=lambda x: x[0])
    
    trades: Dict[str, Trade] = {}
    
    for dt, text in all_blocks:
        # Формат 1: 🟢 BUY · COIN · TF или 🟣 SELL · COIN · TF
        m = re.search(r"[🟢🟣]\s*(BUY|SELL)\s*·\s*([A-Z0-9]+)\s*·\s*(\d+[mhd])", text)
        if m:
            direction, coin, tf = m.group(1), m.group(2), m.group(3)
            
            prices = {}
            for k, pat in [("entry", r"▶️\s*Вход\s*\n?\s*([\d\.,]+)"),
                           ("stop", r"🛑\s*SL\s*\n?\s*([\d\.,]+)"),
                           ("tp1", r"🎯\s*TP1\s*\n?\s*([\d\.,]+)"),
                           ("tp2", r"🎯\s*TP2\s*\n?\s*([\d\.,]+)"),
                           ("tp3", r"🎯\s*TP3\s*\n?\s*([\d\.,]+)")]:
                pm = re.search(pat, text)
                if pm:
                    s = pm.group(1).replace(",", "").replace(" ", "")
                    try:
                        prices[k] = float(s)
                    except:
                        pass
            
            if "entry" in prices and "stop" in prices and "tp1" in prices:
                tid = f"{coin}_{tf}_{direction}_{dt.strftime('%Y%m%d_%H%M')}"
                # Если такой ID уже есть — добавляем суффикс
                base_tid = tid
                i = 1
                while tid in trades:
                    tid = f"{base_tid}_{i}"
                    i += 1
                trades[tid] = Trade(
                    id=tid, coin=coin, tf=tf, direction=direction,
                    entry=prices["entry"], stop=prices["stop"],
                    tp1=prices.get("tp1", 0), tp2=prices.get("tp2", 0), tp3=prices.get("tp3", 0),
                    entry_dt=dt
                )
            continue
        
        # Формат 2: 🤖 ИИ-план сработал — вход · COIN · TF · DIR
        m2 = re.search(r"ИИ-план сработал.*?·\s*([A-Z0-9]+)\s*·\s*(\d+[mhd])\s*·\s*(BUY|SELL)", text, re.I)
        if m2:
            coin, tf, direction = m2.group(1), m2.group(2), m2.group(3)
            
            prices = {}
            for k, pat in [("entry", r"Вход:\s*\n?\s*([\d\.,]+)"),
                           ("stop", r"(?:стоп|SL)\s*\n?\s*([\d\.,]+)"),
                           ("tp1", r"TP1\s*\n?\s*([\d\.,]+)")]:
                pm = re.search(pat, text, re.I)
                if pm:
                    s = pm.group(1).replace(",", "").replace(" ", "")
                    try:
                        prices[k] = float(s)
                    except:
                        pass
            
            if "entry" in prices and "stop" in prices and "tp1" in prices:
                tid = f"{coin}_{tf}_{direction}_{dt.strftime('%Y%m%d_%H%M')}_AI"
                base_tid = tid
                i = 1
                while tid in trades:
                    tid = f"{base_tid}_{i}"
                    i += 1
                trades[tid] = Trade(
                    id=tid, coin=coin, tf=tf, direction=direction,
                    entry=prices["entry"], stop=prices["stop"],
                    tp1=prices.get("tp1", 0),
                    entry_dt=dt
                )
            continue
        
        # События TP/STOP
        ev_match = re.search(r"·\s*([A-Z0-9]+)\s*·\s*(\d+[mhd])\s*·\s*(BUY|SELL)", text, re.I)
        if not ev_match:
            continue
        
        coin, tf, direction = ev_match.group(1), ev_match.group(2), ev_match.group(3)
        
        if "TP3 взят" in text or "Все цели взяты" in text or "цель достигнута" in text:
            ev_type = "TP3"
        elif "TP2 взят" in text:
            ev_type = "TP2"
        elif "TP1 взят" in text:
            ev_type = "TP1"
        elif "🛑" in text and "Стоп" in text:
            ev_type = "STOP"
        else:
            continue
        
        # Ищем сделку
        candidates = [
            t for t in trades.values()
            if t.coin == coin and t.tf == tf and t.direction == direction
            and t.entry_dt and t.entry_dt <= dt
        ]
        if not candidates:
            continue
        
        candidates.sort(key=lambda x: x.entry_dt, reverse=True)
        
        for t in candidates:
            if ev_type == "TP1" and not t.hit_tp1:
                t.hit_tp1 = True
                break
            elif ev_type == "TP2" and t.hit_tp1 and not t.hit_tp2:
                t.hit_tp2 = True
                break
            elif ev_type == "TP3" and not t.hit_tp3:
                t.hit_tp3 = True
                t.close_dt = dt
                break
            elif ev_type == "STOP" and not t.hit_stop:
                t.hit_stop = True
                t.close_dt = dt
                break
    
    return list(trades.values())

# ================= РАСЧЁТ P&L =================
def calc_r(direction: str, entry: float, target: float, stop: float) -> float:
    risk = abs(entry - stop)
    if risk == 0:
        return 0.0
    if direction == "BUY":
        return (target - entry) / risk
    else:
        return (entry - target) / risk

def calc_pnl(trade: Trade, tp1_pct: int, tp2_pct: int, tp3_pct: int, commission_pct: float) -> Optional[Dict]:
    """Считает P&L только для закрытых сделок (STOP или TP3)"""
    if not trade.hit_stop and not trade.hit_tp3:
        return None
    
    r_tp1 = calc_r(trade.direction, trade.entry, trade.tp1, trade.stop)
    r_tp2 = calc_r(trade.direction, trade.entry, trade.tp2, trade.stop) if trade.tp2 else r_tp1
    r_tp3 = calc_r(trade.direction, trade.entry, trade.tp3, trade.stop) if trade.tp3 else r_tp2
    
    pnl_r = 0.0
    outcome = "OPEN"
    
    if trade.hit_stop and not trade.hit_tp1:
        pnl_r = -1.0
        outcome = "STOP"
    elif trade.hit_tp1 and not trade.hit_tp2:
        pnl_r = (tp1_pct / 100.0) * r_tp1
        outcome = "TP1+BE"
    elif trade.hit_tp1 and trade.hit_tp2 and not trade.hit_tp3:
        pnl_r = (tp1_pct / 100.0) * r_tp1 + (tp2_pct / 100.0) * r_tp2 + (tp3_pct / 100.0) * r_tp1
        outcome = "TP2+SL@TP1"
    elif trade.hit_tp3:
        pnl_r = (tp1_pct / 100.0) * r_tp1 + (tp2_pct / 100.0) * r_tp2 + (tp3_pct / 100.0) * r_tp3
        outcome = "TP3"
    
    if outcome != "OPEN" and commission_pct > 0:
        risk = abs(trade.entry - trade.stop)
        if risk > 0:
            comm_r = 2 * (commission_pct / 100.0) * trade.entry / risk
            pnl_r -= comm_r
    
    return {
        "id": trade.id,
        "coin": trade.coin,
        "tf": trade.tf,
        "dir": trade.direction,
        "entry": trade.entry,
        "stop": trade.stop,
        "tp1": trade.tp1,
        "tp2": trade.tp2,
        "tp3": trade.tp3,
        "outcome": outcome,
        "pnl_r": round(pnl_r, 4),
        "r_tp1": round(r_tp1, 3),
        "entry_dt": trade.entry_dt,
        "close_dt": trade.close_dt
    }

# ================= STREAMLIT UI =================
st.set_page_config(page_title="IQTrend Dashboard", layout="wide", page_icon="📈")
st.title("📈 IQTrend Signals — Dashboard")

with st.sidebar:
    st.header("⚙️ Параметры")
    
    # Автоматический поиск файлов
    message_files = find_message_files()
    
    if not message_files:
        st.error("❌ Не найдены файлы messages*.html")
        st.info("Положите в папку файлы:\n• messages.html\n• messages2.html\n• messages3.html\nи т.д.")
        st.stop()
    
    st.success(f"✅ Найдено файлов: {len(message_files)}")
    for f in message_files:
        st.write(f"📄 {f.name}")
    
    deposit = st.number_input("💰 Депозит (USDT)", 100.0, 100000.0, DEFAULT_DEPOSIT, 100.0)
    risk_pct = st.slider("⚠️ Риск на сделку, %", 0.1, 10.0, DEFAULT_RISK, 0.1)
    
    st.markdown("---")
    st.subheader("🎯 Распределение позиции")
    tp1 = st.slider("Закрытие на TP1, %", 0, 100, DEFAULT_TP1_PCT, 5)
    tp2 = st.slider("Закрытие на TP2, %", 0, 100 - tp1, DEFAULT_TP2_PCT, 5)
    tp3 = 100 - tp1 - tp2
    st.info(f"🏁 Остаток на TP3: **{tp3}%**")
    
    comm = st.number_input("💸 Комиссия биржи, % (за вход+выход)", 0.0, 1.0, DEFAULT_COMM, 0.01)
    
    st.markdown("---")
    st.markdown("**Логика управления:**")
    st.markdown("• TP1 → стоп в **безубыток**")
    st.markdown("• TP2 → стоп на **TP1**")
    
    st.markdown("---")
    st.caption("💡 Чтобы добавить новые данные — просто положите messages5.html в папку и обновите страницу (F5)")

# Парсинг
@st.cache_data(show_spinner="Парсим HTML файлы...")
def load_trades(file_list):
    return parse_all_files(file_list)

trades = load_trades(tuple(message_files))  # tuple для хэширования
st.sidebar.success(f"✅ Найдено входов: {len(trades)}")

# Расчёт P&L
results = []
for t in trades:
    if t.tp1 == 0:
        continue
    r = calc_pnl(t, tp1, tp2, tp3, comm)
    if r is None:
        continue
    r["pnl_usd"] = round(r["pnl_r"] * deposit * risk_pct / 100.0, 2)
    results.append(r)

if not results:
    st.error("❌ Нет закрытых сделок для отображения")
    st.stop()

df = pd.DataFrame(results)
df = df.sort_values("entry_dt").reset_index(drop=True)

# Метрики
total = len(df)
wins = (df.pnl_usd > 0).sum()
losses = (df.pnl_usd < 0).sum()
winrate = wins / total * 100 if total else 0
total_pnl_r = df.pnl_r.sum()
total_pnl_usd = df.pnl_usd.sum()
roi = total_pnl_usd / deposit * 100

avg_win = df[df.pnl_usd > 0]["pnl_usd"].mean() if wins else 0
avg_loss = abs(df[df.pnl_usd < 0]["pnl_usd"].mean()) if losses else 0
profit_factor = (df[df.pnl_usd > 0]["pnl_usd"].sum() / abs(df[df.pnl_usd < 0]["pnl_usd"].sum())) if losses else float("inf")

cum = df["pnl_usd"].cumsum()
running_max = cum.cummax()
drawdown = cum - running_max
max_dd = drawdown.min()

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Закрытых сделок", total)
c2.metric("Винрейт", f"{winrate:.1f}%")
c3.metric("P&L (R)", f"{total_pnl_r:+.2f}R")
c4.metric("P&L (USD)", f"${total_pnl_usd:+,.2f}")
c5.metric("ROI", f"{roi:+.2f}%")

c6, c7, c8, c9, c10 = st.columns(5)
c6.metric("Profit Factor", f"{profit_factor:.2f}")
c7.metric("Avg Win", f"${avg_win:.2f}")
c8.metric("Avg Loss", f"${avg_loss:.2f}")
c9.metric("Max Drawdown", f"${max_dd:.2f}")
c10.metric("Прибыльных / Убыточных", f"{wins} / {losses}")

# ================= ГРАФИК РОСТА КАПИТАЛА =================
st.subheader("📈 График роста капитала (Equity Curve)")

equity_data = [{"dt": df["entry_dt"].min() - pd.Timedelta(hours=1), "pnl_usd": 0.0}]
for _, row in df.iterrows():
    equity_data.append({"dt": row["entry_dt"], "pnl_usd": row["pnl_usd"]})

equity_df = pd.DataFrame(equity_data)
equity_df["cum"] = equity_df["pnl_usd"].cumsum() + deposit

fig_eq = go.Figure()
fig_eq.add_trace(go.Scatter(
    x=equity_df["dt"],
    y=equity_df["cum"],
    mode="lines+markers",
    name="Баланс",
    line=dict(color="#1f77b4", width=2),
    fill="tozeroy",
    fillcolor="rgba(31, 119, 180, 0.1)",
    marker=dict(size=4)
))
fig_eq.add_hline(y=deposit, line_dash="dash", line_color="gray",
                 annotation_text=f"Старт ${deposit:.0f}")
fig_eq.update_layout(
    xaxis_title="Дата",
    yaxis_title="Баланс, USDT",
    height=400,
    margin=dict(l=20, r=20, t=20, b=20),
    showlegend=False,
    xaxis=dict(
        tickformat="%d.%m %H:%M",
        tickangle=-45,
        nticks=15
    )
)
st.plotly_chart(fig_eq, use_container_width=True)

# ================= ФИЛЬТРЫ =================
st.sidebar.markdown("---")
st.sidebar.subheader("🔍 Фильтры")

all_tfs = sorted(df["tf"].unique())
selected_tfs = st.sidebar.multiselect("Таймфрейм", all_tfs, default=all_tfs)

all_coins = sorted(df["coin"].unique())
selected_coins = st.sidebar.multiselect("Монета", all_coins, default=all_coins)

all_outcomes = sorted(df["outcome"].unique())
selected_outcomes = st.sidebar.multiselect("Исход", all_outcomes, default=all_outcomes)

df_filtered = df.copy()
if selected_tfs:
    df_filtered = df_filtered[df_filtered["tf"].isin(selected_tfs)]
if selected_coins:
    df_filtered = df_filtered[df_filtered["coin"].isin(selected_coins)]
if selected_outcomes:
    df_filtered = df_filtered[df_filtered["outcome"].isin(selected_outcomes)]

# ================= ВКЛАДКИ =================
tab1, tab2, tab3, tab4 = st.tabs(["📊 Обзор", "💼 Сделки", "🪙 Монеты", "📥 Экспорт"])

with tab1:
    st.subheader("📋 Распределение исходов")
    outcome_counts = df_filtered.outcome.value_counts().reset_index()
    outcome_counts.columns = ["Исход", "Количество"]
    outcome_counts["Процент"] = (outcome_counts["Количество"] / len(df_filtered) * 100).round(1)
    
    c_left, c_right = st.columns(2)
    with c_left:
        st.dataframe(outcome_counts, use_container_width=True, hide_index=True)
    with c_right:
        fig_pie = px.pie(outcome_counts, values="Количество", names="Исход",
                         hole=0.4, color_discrete_sequence=px.colors.qualitative.Set2)
        st.plotly_chart(fig_pie, use_container_width=True)
    
    st.subheader("⏱ Статистика по таймфреймам")
    tf_stats = df_filtered.groupby("tf").agg(
        trades=("pnl_usd", "count"),
        pnl_usd=("pnl_usd", "sum"),
        pnl_r=("pnl_r", "sum"),
        wr=("pnl_usd", lambda x: (x > 0).mean() * 100)
    ).sort_values("pnl_usd", ascending=False).reset_index()
    
    st.dataframe(tf_stats, use_container_width=True, hide_index=True)
    
    fig_tf = px.bar(tf_stats, x="tf", y="pnl_usd", color="wr",
                    color_continuous_scale="RdYlGn",
                    title="P&L и винрейт по таймфреймам")
    st.plotly_chart(fig_tf, use_container_width=True)
    
    st.subheader("🧭 BUY vs SELL")
    dir_stats = df_filtered.groupby("dir").agg(
        trades=("pnl_usd", "count"),
        pnl_usd=("pnl_usd", "sum"),
        wr=("pnl_usd", lambda x: (x > 0).mean() * 100)
    ).reset_index()
    st.dataframe(dir_stats, use_container_width=True, hide_index=True)
    
    fig_dir = px.pie(dir_stats, values="pnl_usd", names="dir",
                     title="Распределение P&L по направлениям",
                     color="dir", color_discrete_map={"BUY": "#2ca02c", "SELL": "#d62728"})
    st.plotly_chart(fig_dir, use_container_width=True)

with tab2:
    st.subheader("💼 Все сделки")
    
    df_show = df_filtered.copy()
    df_show["entry_date"] = df_show["entry_dt"].dt.strftime("%Y-%m-%d %H:%M")
    df_show["close_date"] = df_show["close_dt"].dt.strftime("%Y-%m-%d %H:%M")
    
    st.dataframe(
        df_show.sort_values("entry_dt", ascending=False)[
            ["entry_date", "close_date", "coin", "tf", "dir", "entry", "stop",
             "tp1", "tp2", "tp3", "outcome", "pnl_r", "pnl_usd"]
        ],
        use_container_width=True, hide_index=True
    )

with tab3:
    st.subheader("🪙 Топ монет по P&L")
    coin_stats = df_filtered.groupby("coin").agg(
        trades=("pnl_usd", "count"),
        pnl_usd=("pnl_usd", "sum"),
        pnl_r=("pnl_r", "sum"),
        wr=("pnl_usd", lambda x: (x > 0).mean() * 100)
    ).sort_values("pnl_usd", ascending=False).reset_index()
    
    st.dataframe(coin_stats, use_container_width=True, hide_index=True)
    
    fig_coin = px.bar(
        coin_stats.head(15), x="coin", y="pnl_usd",
        color="pnl_usd", color_continuous_scale=["#d62728", "#2ca02c"],
        title="Топ-15 монет по P&L (USD)",
        labels={"pnl_usd": "P&L, USD", "coin": "Монета"}
    )
    fig_coin.update_layout(height=450)
    st.plotly_chart(fig_coin, use_container_width=True)

with tab4:
    st.subheader("📥 Экспорт в CSV")
    csv = df_filtered.to_csv(index=False).encode("utf-8")
    st.download_button(
        label="⬇️ Скачать CSV",
        data=csv,
        file_name="iqtrend_trades.csv",
        mime="text/csv"
    )
    st.info("Файл содержит отфильтрованные сделки с текущими параметрами.")

st.markdown("---")
date_min = df["entry_dt"].min().strftime("%Y-%m-%d") if len(df) > 0 else "N/A"
date_max = df["entry_dt"].max().strftime("%Y-%m-%d") if len(df) > 0 else "N/A"
st.caption(f"📅 Период: {date_min} — {date_max} · Закрытых сделок: {len(df)} · "
           f"Параметры: депозит ${deposit}, риск {risk_pct}%, "
           f"TP1/TP2/TP3 = {tp1}/{tp2}/{tp3}%, комиссия {comm}%")