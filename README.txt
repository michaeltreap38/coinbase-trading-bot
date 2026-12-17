COINBASE MULTI-CRYPTO PAPER TRADING BOT

WHAT IT DOES
- Uses Coinbase's public Advanced Trade market-data endpoints (no login or API key).
- Selects up to 50 USD spot markets ranked by the reported 24-hour volume.
- Checks hourly candles with a simple balanced EMA 9/21 + RSI signal.
- Simulates buys/sells against a $100 paper account and stores activity in SQLite.
- Simulates a 5% stop loss, 8% take profit, and 4% trailing stop.
- Maximum 5 simultaneous positions; target position size is 20% of available cash.

IMPORTANT LIMITATIONS
- PAPER ONLY. This app cannot place real Coinbase orders and does not connect to your account.
- This is a starter prototype, not a guarantee of profit or a validated investment strategy.
- It scans only when you press the Scan button. It is not a hosted 24/7 service.
- Coinbase public market endpoints may change, impose limits, or return fewer than 50 USD pairs.
- Estimated fees are a rough placeholder; actual fees, spreads, and slippage vary.
- SQLite state is stored locally in paper_bot.sqlite3. Keep that file to preserve your simulated account.

RUN ON A COMPUTER
1. Install Python 3.10 or newer.
2. Unzip this folder.
3. Open a terminal in the folder.
4. Run: python -m pip install -r requirements.txt
5. Run: streamlit run app.py
6. Open the local URL shown by Streamlit (usually http://localhost:8501).

ANDROID
The project is not an installable Android app. To use it on your phone, it must be run on a computer or hosted server and made accessible securely through a browser. Do not expose an unauthenticated Streamlit server to the public internet.

RESET
Use the Reset paper account button in the app to return to $100 and clear positions/trade history.

COINBASE API CONTEXT
Coinbase documents public market-data endpoints under:
https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/public
Automated real trading would require a separate, carefully secured Coinbase Advanced Trade API integration and explicit trade permission. Do not share API secrets in chat.
