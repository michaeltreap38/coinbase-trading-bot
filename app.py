import sqlite3, time, math
from datetime import datetime, timezone
import requests
import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh
BASE = "https://api.coinbase.com/api/v3/brokerage/market"
DB = "paper_bot.sqlite3"
STARTING_CASH = 100.0
MAX_POSITIONS = 5
POSITION_FRACTION = 0.20
STOP_LOSS = 0.05
TAKE_PROFIT = 0.08
TRAILING_STOP = 0.04
FEE_ESTIMATE = 0.006  # conservative placeholder for simulated round-trip trading costs

st.set_page_config(page_title="Coinbase Paper Trading Bot", page_icon="📈", layout="wide")
st.title("📈 Coinbase Multi-Crypto Paper Trading Bot")
st.caption("Paper mode only · Public Coinbase market data · No account connection or real orders")

@st.cache_data(ttl=300)
def get_products():
    r = requests.get(f"{BASE}/products", params={"product_type":"SPOT", "limit":250}, timeout=20)
    r.raise_for_status()
    data = r.json()
    products = data.get("products", [])
    rows = []
    for p in products:
        if p.get("quote_currency_id") != "USD":
            continue
        if p.get("trading_disabled") or p.get("status") not in (None, "online"):
            continue
        try:
            vol = float(p.get("volume_24h", 0) or 0)
        except (TypeError, ValueError):
            vol = 0
        rows.append({"product_id":p.get("product_id"), "base":p.get("base_currency_id"), "volume":vol})
    return sorted(rows, key=lambda x:x["volume"], reverse=True)[:50]

@st.cache_data(ttl=120)
def get_candles(product_id):
    end = int(time.time())
    start = end - 100 * 3600
    url = f"{BASE}/products/{product_id}/candles"
    r = requests.get(url, params={"start":start,"end":end,"granularity":"ONE_HOUR","limit":100}, timeout=20)
    r.raise_for_status()
    candles = r.json().get("candles", [])
    df = pd.DataFrame(candles)
    if df.empty or "close" not in df:
        return pd.DataFrame()
    for c in ["start","open","high","low","close","volume"]:
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.sort_values("start").reset_index(drop=True)

def init_db():
    with sqlite3.connect(DB) as con:
        con.execute("CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY CHECK(id=1), cash REAL NOT NULL)")
        con.execute("INSERT OR IGNORE INTO account(id,cash) VALUES(1,?)", (STARTING_CASH,))
        con.execute("CREATE TABLE IF NOT EXISTS positions (product_id TEXT PRIMARY KEY, base TEXT, qty REAL, entry REAL, peak REAL, opened TEXT)")
        con.execute("CREATE TABLE IF NOT EXISTS trades (id INTEGER PRIMARY KEY AUTOINCREMENT, product_id TEXT, side TEXT, qty REAL, price REAL, pnl REAL, time TEXT, note TEXT)")

def account():
    with sqlite3.connect(DB) as con:
        cash = con.execute("SELECT cash FROM account WHERE id=1").fetchone()[0]
        positions = pd.read_sql_query("SELECT * FROM positions", con)
        trades = pd.read_sql_query("SELECT * FROM trades ORDER BY id DESC LIMIT 100", con)
    return cash, positions, trades

def set_cash(value):
    with sqlite3.connect(DB) as con:
        con.execute("UPDATE account SET cash=? WHERE id=1", (float(value),))

def add_trade(product, side, qty, price, pnl, note):
    with sqlite3.connect(DB) as con:
        con.execute("INSERT INTO trades(product_id,side,qty,price,pnl,time,note) VALUES(?,?,?,?,?,?,?)",
          (product,side,qty,price,pnl,datetime.now(timezone.utc).isoformat(),note))

def evaluate(df):
    if len(df) < 30:
        return "WAIT", None
    close = df["close"].astype(float)
    ema9 = close.ewm(span=9, adjust=False).mean()
    ema21 = close.ewm(span=21, adjust=False).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / loss.replace(0, float('nan'))
    rsi = 100 - (100 / (1 + rs))
    last_price = float(close.iloc[-1])
    last_rsi = float(rsi.iloc[-1]) if pd.notna(rsi.iloc[-1]) else 50.0
    # Balanced trend-following signal: trend confirmation plus RSI guardrail.
    if ema9.iloc[-1] > ema21.iloc[-1] and close.iloc[-1] > ema21.iloc[-1] and 45 <= last_rsi <= 68:
        return "BUY", (last_price, last_rsi)
    if ema9.iloc[-1] < ema21.iloc[-1] or last_rsi >= 75:
        return "SELL", (last_price, last_rsi)
    return "HOLD", (last_price, last_rsi)

def run_scan(products):
    cash, positions, _ = account()
    held = {r.product_id:r for r in positions.itertuples()} if not positions.empty else {}
    signals, errors = [], []
    for p in products:
        pid, base = p["product_id"], p["base"]
        try:
            df = get_candles(pid)
            signal, metrics = evaluate(df)
            if metrics is None:
                continue
            price, rsi = metrics
            signals.append({"Coin":base,"Pair":pid,"Price USD":price,"RSI":round(rsi,1),"Signal":signal,"24h volume":p["volume"]})
            if pid in held:
                pos = held[pid]
                peak = max(float(pos.peak), price)
                exit_reason = None
                if price <= float(pos.entry) * (1-STOP_LOSS): exit_reason = "Stop loss"
                elif price >= float(pos.entry) * (1+TAKE_PROFIT): exit_reason = "Take profit"
                elif price <= peak * (1-TRAILING_STOP): exit_reason = "Trailing stop"
                elif signal == "SELL": exit_reason = "Trend exit"
                if exit_reason:
                    gross = float(pos.qty) * price
                    fee = gross * FEE_ESTIMATE
                    proceeds = gross - fee
                    pnl = proceeds - float(pos.qty)*float(pos.entry)
                    with sqlite3.connect(DB) as con:
                        con.execute("UPDATE account SET cash=cash+? WHERE id=1", (proceeds,))
                        con.execute("DELETE FROM positions WHERE product_id=?", (pid,))
                    add_trade(pid,"SELL",float(pos.qty),price,pnl,exit_reason)
                else:
                    with sqlite3.connect(DB) as con:
                        con.execute("UPDATE positions SET peak=? WHERE product_id=?", (peak,pid))
            else:
                cash, current, _ = account()
                if signal == "BUY" and len(current) < MAX_POSITIONS and cash >= 5:
                    spend = min(cash * POSITION_FRACTION, STARTING_CASH * POSITION_FRACTION)
                    fee = spend * FEE_ESTIMATE / 2
                    qty = (spend-fee)/price
                    with sqlite3.connect(DB) as con:
                        con.execute("UPDATE account SET cash=cash-? WHERE id=1", (spend,))
                        con.execute("INSERT OR REPLACE INTO positions(product_id,base,qty,entry,peak,opened) VALUES(?,?,?,?,?,?)",
                          (pid,base,qty,price,price,datetime.now(timezone.utc).isoformat()))
                    add_trade(pid,"BUY",qty,price,0,"EMA trend + RSI entry")
        except Exception as e:
            errors.append(f"{pid}: {str(e)[:140]}")
    return pd.DataFrame(signals), errors

init_db()
with st.sidebar:
    st.subheader("Bot controls")
    st.write("**Mode:** PAPER ONLY")
    st.write("Starting balance: **$100.00**")
    st.write("Universe: **Top 50 USD spot pairs by 24h volume**")
    st.write("Scan interval: **Manual refresh**")
    st.caption("Keep this app open and press Scan to update simulated trades. It is not a hosted 24/7 service.")
    if st.button("Reset paper account", type="secondary"):
        with sqlite3.connect(DB) as con:
            con.execute("UPDATE account SET cash=? WHERE id=1",(STARTING_CASH,))
            con.execute("DELETE FROM positions")
            con.execute("DELETE FROM trades")
        st.cache_data.clear()
        st.rerun()

cash, pos, trades = account()
products = []
try:
    products = get_products()
    st.success(f"Loaded {len(products)} eligible Coinbase USD spot markets from public market data.")
except Exception as e:
    st.error(f"Could not load Coinbase public markets: {e}")

st_autorefresh(interval=300000, key="auto_refresh")

scan_due = time.time() - st.session_state.get("last_scan_time", 0) >= 300

if st.button("🔎 Scan markets and simulate trades", type="primary", disabled=not products) or (scan_due and products):
    with st.spinner("Checking hourly candles for up to 50 markets..."):
        signals, errors = run_scan(products)
        st.session_state["signals"] = signals
        st.session_state["scan_errors"] = errors
        st.session_state["last_scan_time"] = time.time()
    st.success("Scan finished. Any orders shown are simulated only.")

cash, pos, trades = account()
prices = {}
if not pos.empty:
    for p in pos.itertuples():
        try:
            d = get_candles(p.product_id)
            if not d.empty: prices[p.product_id] = float(d.close.iloc[-1])
        except Exception: pass
market_value = sum(float(r.qty)*prices.get(r.product_id,float(r.entry)) for r in pos.itertuples()) if not pos.empty else 0
portfolio = cash + market_value
pnl = portfolio - STARTING_CASH
c1,c2,c3,c4 = st.columns(4)
c1.metric("Cash",f"${cash:,.2f}")
c2.metric("Open positions",str(len(pos)))
c3.metric("Portfolio value",f"${portfolio:,.2f}")
c4.metric("Paper P/L",f"${pnl:,.2f}",f"{pnl/STARTING_CASH*100:.2f}%")

st.subheader("Market signals")
if "signals" in st.session_state:
    sig = st.session_state["signals"]
    if not sig.empty:
        st.dataframe(sig.sort_values(["Signal","24h volume"],ascending=[True,False]), use_container_width=True, hide_index=True)
    else: st.info("No usable signals returned in the last scan.")
    if st.session_state.get("scan_errors"):
        with st.expander("Market data warnings"):
            st.write("\n".join(st.session_state["scan_errors"][:20]))
else:
    st.info("Press Scan markets to begin. The strategy uses hourly EMA 9/21 trend confirmation and an RSI filter.")

st.subheader("Today's Paper Trading P/L")

if not trades.empty:
    daily = trades.copy()
    daily["time"] = pd.to_datetime(daily["time"], utc=True)
    today = datetime.now(timezone.utc).date()
    daily = daily[daily["time"].dt.date == today]
    daily_pnl = daily["pnl"].sum()
    st.metric("Today's realized profit/loss", f"${daily_pnl:.2f}")
else:
    st.metric("Today's realized profit/loss", "$0.00")
st.subheader("Open paper positions")
if pos.empty:
    st.write("No open positions yet.")
else:
    view=[]
    for r in pos.itertuples():
        price=prices.get(r.product_id,float(r.entry)); value=float(r.qty)*price
        view.append({"Coin":r.base,"Pair":r.product_id,"Quantity":r.qty,"Entry":r.entry,"Last price":price,"Unrealized P/L":value-float(r.qty)*float(r.entry)})
    st.dataframe(pd.DataFrame(view),use_container_width=True,hide_index=True)

st.subheader("Recent simulated trades")
if trades.empty: st.write("No simulated trades yet.")
else:
    t=trades.copy()
    t["time"]=pd.to_datetime(t["time"],utc=True).dt.strftime("%Y-%m-%d %H:%M UTC")
    st.dataframe(t[["time","product_id","side","qty","price","pnl","note"]],use_container_width=True,hide_index=True)

st.divider()
st.caption("Risk note: this is an educational paper-trading prototype, not a profitable-strategy guarantee. Fees/slippage are approximated, hourly candles can be delayed, and a stop-loss cannot guarantee an exit price. No live-trading code or API credentials are included.")
