"""
Kite Stock Portfolio Technical & Momentum Analyzer.
Analyzes user's equity holdings with RSI(14), 20-EMA, 50-SMA, RVOL, and P&L%
to generate actionable BUY / HOLD / SELL recommendations.
"""

import os
import json
import time
from typing import Dict, Any, List, Optional
import pandas as pd
import yfinance as yf

HOLDINGS_CACHE_FILE = os.path.expanduser(
    "~/.gemini/antigravity/scratch/nifty50-pulse/.kite_holdings_cache.json"
)


class StockPortfolioAnalyzer:
    """Persists synced Kite equity holdings and generates Buy/Hold/Sell ratings."""

    def load_holdings(self) -> List[Dict[str, Any]]:
        if os.path.exists(HOLDINGS_CACHE_FILE):
            try:
                with open(HOLDINGS_CACHE_FILE, "r") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    return data
            except Exception:
                pass
        return []

    def save_holdings(self, holdings: List[Dict[str, Any]]) -> None:
        try:
            with open(HOLDINGS_CACHE_FILE, "w") as f:
                json.dump(holdings, f, indent=2)
        except Exception:
            pass

    @staticmethod
    def _compute_rsi(series: pd.Series, period: int = 14) -> float:
        if len(series) < period + 1:
            return 50.0
        delta = series.diff()
        gain = delta.clip(lower=0.0).rolling(window=period).mean()
        loss = (-delta.clip(upper=0.0)).rolling(window=period).mean()
        last_loss = float(loss.iloc[-1])
        if last_loss == 0:
            return 100.0
        rs = float(gain.iloc[-1]) / last_loss
        return round(100.0 - (100.0 / (1.0 + rs)), 1)

    def analyze_portfolio(self, holdings: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Fetches 6-month daily history for all held stocks and scores Buy/Hold/Sell."""
        if not holdings:
            return {
                "stocks": [],
                "total_invested": 0.0,
                "total_current": 0.0,
                "total_pnl": 0.0,
                "total_pnl_pct": 0.0,
                "counts": {"BUY": 0, "HOLD": 0, "SELL": 0},
            }

        yf_symbols = []
        for h in holdings:
            sym = h["symbol"].strip().upper()
            suffix = ".BO" if h.get("exchange") == "BSE" else ".NS"
            yf_symbols.append(f"{sym}{suffix}")

        hist_data = None
        try:
            hist_data = yf.download(
                " ".join(yf_symbols),
                period="6mo",
                interval="1d",
                progress=False,
                timeout=12,
                group_by="ticker",
            )
        except Exception:
            hist_data = None

        analyzed = []
        total_invested = 0.0
        total_current = 0.0
        counts = {"BUY": 0, "HOLD": 0, "SELL": 0}

        for h, ysym in zip(holdings, yf_symbols):
            sym = h["symbol"]
            qty = int(h["qty"])
            avg_p = float(h["avg_price"])
            ltp = float(h.get("ltp", 0.0) or 0.0)

            # Extract stock OHLCV
            df_s = None
            try:
                if hist_data is not None and not hist_data.empty:
                    if len(yf_symbols) == 1:
                        df_s = hist_data
                    elif isinstance(hist_data.columns, pd.MultiIndex) and ysym in hist_data.columns.get_level_values(0):
                        df_s = hist_data[ysym]
            except Exception:
                df_s = None

            rsi = 50.0
            ema20 = ltp
            sma50 = ltp
            rvol = 1.0
            high_6m = ltp

            if df_s is not None and not df_s.empty and "Close" in df_s.columns:
                closes = df_s["Close"].dropna()
                if len(closes) >= 2:
                    if ltp <= 0:
                        ltp = round(float(closes.iloc[-1]), 2)
                    rsi = self._compute_rsi(closes, 14)
                    ema20 = round(float(closes.ewm(span=20, adjust=False).mean().iloc[-1]), 2)
                    sma50 = round(
                        float(closes.rolling(window=min(50, len(closes))).mean().iloc[-1]),
                        2,
                    )
                    high_6m = round(float(closes.max()), 2)
                if "Volume" in df_s.columns:
                    vols = df_s["Volume"].dropna()
                    if len(vols) >= 5:
                        avg_v = float(vols.iloc[:-1].tail(20).mean())
                        if avg_v > 0:
                            rvol = round(float(vols.iloc[-1]) / avg_v, 2)

            invested = avg_p * qty
            current = ltp * qty
            pnl = float(h["pnl"]) if (h.get("source") == "kite" and "pnl" in h) else (current - invested)
            pnl_pct = ((pnl / invested) * 100.0) if invested > 0 else 0.0
            total_invested += invested
            total_current += (invested + pnl) if h.get("source") == "kite" else current

            # Rule-based scoring (0-100) for Buy / Hold / Sell
            score = 50
            if ltp > ema20:
                score += 15
            else:
                score -= 12
            if ltp > sma50:
                score += 15
            else:
                score -= 15
            if 40 <= rsi <= 65:
                score += 10
            elif rsi < 35:
                score += 5  # Oversold bounce / accumulate zone if trend intact
            elif rsi > 72:
                score -= 15  # Overbought profit-booking zone
            if rvol >= 1.3 and ltp > ema20:
                score += 10

            # Decision mapping
            if ltp > ema20 and ltp > sma50 and 38 <= rsi <= 63:
                action = "BUY / ACCUMULATE"
                bucket = "BUY"
                color = "#00e676"
                reason = (
                    f"Strong uptrend above 20-EMA (₹{ema20:,.1f}) & 50-SMA (₹{sma50:,.1f}) with healthy RSI ({rsi}). "
                    f"Good candidate to add on dips; trail SL below ₹{ema20:,.0f}."
                )
            elif rsi >= 72 or (pnl_pct >= 25 and ltp < ema20):
                action = "SELL / BOOK PROFIT"
                bucket = "SELL"
                color = "#ff5252"
                reason = (
                    f"Overbought RSI ({rsi}) / momentum exhaustion ({pnl_pct:+.1f}% return). "
                    f"Book partial or full profits; strict trailing SL at ₹{ema20:,.0f}."
                )
            elif ltp < ema20 and ltp < sma50 and rsi < 45:
                action = "SELL / EXIT WEAKNESS"
                bucket = "SELL"
                color = "#ff5252"
                reason = (
                    f"Bearish structure below 20-EMA (₹{ema20:,.1f}) & 50-SMA (₹{sma50:,.1f}) with weak RSI ({rsi}). "
                    "Avoid averaging down; exit on weak bounces or wait for 20-EMA reclaim."
                )
            else:
                action = "HOLD"
                bucket = "HOLD"
                color = "#64b5f6"
                reason = (
                    f"Consolidating near 20-EMA (₹{ema20:,.1f}) / 50-SMA (₹{sma50:,.1f}) with RSI {rsi}. "
                    f"Maintain position with stop-loss below ₹{min(ema20, sma50) * 0.97:,.0f}."
                )

            counts[bucket] += 1
            analyzed.append({
                "symbol": sym,
                "exchange": h.get("exchange", "NSE"),
                "qty": qty,
                "avg_price": round(avg_p, 2),
                "ltp": round(ltp, 2),
                "invested": round(invested, 2),
                "current": round(current, 2),
                "pnl": round(pnl, 2),
                "pnl_pct": round(pnl_pct, 2),
                "rsi": rsi,
                "ema20": ema20,
                "sma50": sma50,
                "rvol": rvol,
                "high_6m": high_6m,
                "score": max(0, min(100, score)),
                "action": action,
                "bucket": bucket,
                "color": color,
                "reason": reason,
            })

        total_pnl = total_current - total_invested
        total_pnl_pct = (total_pnl / total_invested * 100.0) if total_invested > 0 else 0.0

        return {
            "stocks": analyzed,
            "total_invested": round(total_invested, 2),
            "total_current": round(total_current, 2),
            "total_pnl": round(total_pnl, 2),
            "total_pnl_pct": round(total_pnl_pct, 2),
            "counts": counts,
        }
