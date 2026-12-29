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
FUNDAMENTAL_CACHE_FILE = os.path.expanduser(
    "~/.gemini/antigravity/scratch/nifty50-pulse/.fundamental_picks_cache.json"
)
STOCK_INFO_CACHE_FILE = os.path.expanduser(
    "~/.gemini/antigravity/scratch/nifty50-pulse/.stock_info_cache.json"
)

FUNDAMENTAL_CANDIDATES = [
    {"symbol": "HDFCBANK", "sector": "Banking & Financials", "theme": "Credit Growth & Margin Recovery"},
    {"symbol": "ICICIBANK", "sector": "Banking & Financials", "theme": "Best-in-Class RoA & Asset Quality"},
    {"symbol": "TCS", "sector": "IT Services", "theme": "USD/INR Tailwind & AI Deal Pipeline"},
    {"symbol": "INFY", "sector": "IT Services", "theme": "BFSI Revival & Strong Dividend Yield"},
    {"symbol": "BHARTIARTL", "sector": "Telecom", "theme": "ARPU Expansion & Free Cash Flow Surge"},
    {"symbol": "LT", "sector": "Infrastructure & Capex", "theme": "India Capex & Defense Order Book"},
    {"symbol": "SUNPHARMA", "sector": "Pharma & Healthcare", "theme": "Specialty Portfolio & Defensive Growth"},
    {"symbol": "M&M", "sector": "Automobiles", "theme": "SUV Leadership & Tractor Recovery"},
    {"symbol": "ITC", "sector": "FMCG & Consumer", "theme": "Defensive Cash Flow & Demerger Value"},
    {"symbol": "BEL", "sector": "Defense & PSU", "theme": "Indigenization & Multi-Year Order Visibility"},
    {"symbol": "TITAN", "sector": "Consumer Discretionary", "theme": "Wedding Demand & Retail Expansion"},
    {"symbol": "BAJFINANCE", "sector": "NBFC", "theme": "AUM Growth & Rate-Cut Beneficiary"},
]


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

    def _get_cached_fundamentals(self, ysym: str, ltp: float) -> Dict[str, Any]:
        """Fetches & caches 15-min fundamental snapshot (ROE, P/E, Rev Growth, Analyst Upside)."""
        now = time.time()
        cache_all: Dict[str, Any] = {}
        if os.path.exists(STOCK_INFO_CACHE_FILE):
            try:
                with open(STOCK_INFO_CACHE_FILE, "r") as f:
                    cache_all = json.load(f)
            except Exception:
                cache_all = {}

        entry = cache_all.get(ysym)
        if isinstance(entry, dict) and (now - entry.get("ts", 0) < 900):
            return entry

        res = {"roe_pct": 14.0, "pe": 24.0, "rev_g": 10.0, "upside_pct": 10.0, "ts": now}
        try:
            info = yf.Ticker(ysym).info or {}
            if info.get("returnOnEquity") is not None:
                res["roe_pct"] = round(float(info["returnOnEquity"]) * 100.0, 1)
            if info.get("trailingPE") is not None:
                res["pe"] = round(float(info["trailingPE"]), 1)
            if info.get("revenueGrowth") is not None:
                res["rev_g"] = round(float(info["revenueGrowth"]) * 100.0, 1)
            if info.get("targetMeanPrice") and ltp > 0:
                res["upside_pct"] = round(((float(info["targetMeanPrice"]) - ltp) / ltp) * 100.0, 1)
        except Exception:
            pass

        cache_all[ysym] = res
        try:
            with open(STOCK_INFO_CACHE_FILE, "w") as f:
                json.dump(cache_all, f)
        except Exception:
            pass
        return res

    def analyze_portfolio(self, holdings: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Fetches 1-year daily history + fundamentals for all held stocks and scores 3-Year Buy/Hold/Sell."""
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
                period="1y",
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
            sma200 = ltp
            rvol = 1.0
            high_1y = ltp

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
                    sma200 = round(
                        float(closes.rolling(window=min(200, len(closes))).mean().iloc[-1]),
                        2,
                    )
                    high_1y = round(float(closes.max()), 2)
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

            fund = self._get_cached_fundamentals(ysym, ltp)
            roe_pct = fund["roe_pct"]
            pe = fund["pe"]
            rev_g = fund["rev_g"]
            upside_pct = fund["upside_pct"]

            # 3-Year Long-Term Investment Scoring (Fundamentals + 200-SMA Structural Trend)
            score = 50
            if roe_pct >= 15.0:
                score += 18
            elif roe_pct < 8.0:
                score -= 18
            if rev_g >= 10.0:
                score += 10
            elif rev_g < 0:
                score -= 12
            if 0 < pe <= 35.0:
                score += 10
            elif pe > 70.0:
                score -= 12
            if ltp >= sma200:
                score += 12
            else:
                score -= 10
            if upside_pct >= 12.0:
                score += 8

            # 3-Year Horizon Decision Mapping
            if (roe_pct >= 14.0 or rev_g >= 10.0) and (0 < pe <= 50.0) and rsi <= 62.0 and (ltp >= sma200 or upside_pct >= 15.0):
                action = "BUY / ACCUMULATE (3-Yr)"
                bucket = "BUY"
                color = "#059669"
                reason = (
                    f"3-Yr Compounder: Strong ROE ({roe_pct}%), Rev Growth ({rev_g:+.1f}%), P/E {pe}, Analyst Upside {upside_pct:+.1f}%. "
                    f"RSI ({rsi}) offers a healthy accumulation zone above/near 200-SMA (₹{sma200:,.0f})."
                )
            elif (roe_pct < 8.0 and ltp < sma200) or (rev_g < -5.0 and ltp < sma200) or (pe > 85.0 and rev_g < 8.0):
                action = "SELL / REALLOCATE (3-Yr)"
                bucket = "SELL"
                color = "#ff5252"
                reason = (
                    f"3-Yr Thesis Weakness: Low ROE ({roe_pct}%) / slowing growth ({rev_g:+.1f}%) or stretched P/E ({pe}) "
                    f"below 200-SMA (₹{sma200:,.0f}). Consider rotating capital into higher-ROE compounders."
                )
            else:
                action = "HOLD (3-Yr Compounder)"
                bucket = "HOLD"
                color = "#2563eb"
                reason = (
                    f"Solid 3-Yr Trajectory: ROE {roe_pct}%, P/E {pe}, 200-SMA ₹{sma200:,.0f}, Analyst Upside {upside_pct:+.1f}%. "
                    "Hold through short-term swings; add more only on dips toward 50/200-SMA."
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
                "sma200": sma200,
                "roe_pct": roe_pct,
                "pe": pe,
                "rev_g": rev_g,
                "upside_pct": upside_pct,
                "rvol": rvol,
                "high_6m": high_1y,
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

    def recommend_portfolio_additions(
        self,
        existing_symbols: List[str],
        macro_data: Optional[Dict[str, Any]] = None,
        top_n: int = 4,
    ) -> List[Dict[str, Any]]:
        """
        Screens fundamentally strong NSE blue-chips not yet in the user's portfolio
        using live fundamentals (ROE, P/E, Revenue Growth, Analyst Upside),
        technical RSI/20-EMA alignment, and current macro/news tailwinds.
        """
        held_set = {s.strip().upper() for s in (existing_symbols or [])}
        now = time.time()
        cached_pool: List[Dict[str, Any]] = []

        if os.path.exists(FUNDAMENTAL_CACHE_FILE):
            try:
                with open(FUNDAMENTAL_CACHE_FILE, "r") as f:
                    c_obj = json.load(f)
                if isinstance(c_obj, dict) and (now - c_obj.get("ts", 0) < 900):
                    cached_pool = c_obj.get("items", [])
            except Exception:
                pass

        if not cached_pool:
            rates = (macro_data or {}).get("rates", {})
            usdinr_p = float(rates.get("usdinr", {}).get("price", 84.0) or 84.0)
            brent_p = float(rates.get("brent", {}).get("price", 75.0) or 75.0)
            news_blob = " ".join(
                str(n.get("title", "")).lower() for n in (macro_data or {}).get("news", [])
            )

            # Batch download 3-month prices for RSI/EMA
            syms = [f"{c['symbol']}.NS" for c in FUNDAMENTAL_CANDIDATES]
            px_data = None
            try:
                px_data = yf.download(
                    " ".join(syms), period="3mo", interval="1d", progress=False, timeout=10, group_by="ticker"
                )
            except Exception:
                px_data = None

            for c in FUNDAMENTAL_CANDIDATES:
                sym = c["symbol"]
                ysym = f"{sym}.NS"
                ltp = 0.0
                rsi = 50.0
                ema20 = 0.0
                try:
                    if px_data is not None and not px_data.empty and isinstance(px_data.columns, pd.MultiIndex):
                        if ysym in px_data.columns.get_level_values(0):
                            closes = px_data[ysym]["Close"].dropna()
                            if len(closes) >= 2:
                                ltp = round(float(closes.iloc[-1]), 2)
                                rsi = self._compute_rsi(closes, 14)
                                ema20 = round(float(closes.ewm(span=20, adjust=False).mean().iloc[-1]), 2)
                except Exception:
                    pass

                # Fetch fundamental snapshot
                roe_pct = 16.0
                pe = 22.0
                rev_g = 12.0
                upside_pct = 12.0
                rec_key = "buy"
                try:
                    info = yf.Ticker(ysym).info or {}
                    if info.get("currentPrice") and ltp <= 0:
                        ltp = round(float(info["currentPrice"]), 2)
                    if info.get("returnOnEquity") is not None:
                        roe_pct = round(float(info["returnOnEquity"]) * 100.0, 1)
                    if info.get("trailingPE") is not None:
                        pe = round(float(info["trailingPE"]), 1)
                    if info.get("revenueGrowth") is not None:
                        rev_g = round(float(info["revenueGrowth"]) * 100.0, 1)
                    if info.get("targetMeanPrice") and ltp > 0:
                        upside_pct = round(((float(info["targetMeanPrice"]) - ltp) / ltp) * 100.0, 1)
                    if info.get("recommendationKey"):
                        rec_key = str(info["recommendationKey"]).replace("_", " ").title()
                except Exception:
                    pass

                score = 50
                if roe_pct >= 15.0:
                    score += 15
                if 0 < pe <= 35.0:
                    score += 10
                if rev_g >= 8.0:
                    score += 10
                if upside_pct >= 10.0:
                    score += 15
                if 38.0 <= rsi <= 62.0:
                    score += 10

                # Macro & News tailwind adjustments
                macro_note = ""
                if c["sector"] in ("IT Services", "Pharma & Healthcare") and usdinr_p >= 85.0:
                    score += 8
                    macro_note = f"Weak Rupee (₹{usdinr_p:.1f}) boosts export margins."
                elif c["sector"] in ("Banking & Financials", "Automobiles", "Consumer Discretionary") and brent_p < 80.0:
                    score += 8
                    macro_note = f"Benign Brent Crude (${brent_p:.1f}) supports domestic demand."
                elif sym.lower() in news_blob or c["sector"].split()[0].lower() in news_blob:
                    score += 6
                    macro_note = "Positive sector catalyst in live Google Finance headlines."
                else:
                    macro_note = c["theme"]

                cached_pool.append({
                    "symbol": sym,
                    "sector": c["sector"],
                    "ltp": ltp,
                    "roe_pct": roe_pct,
                    "pe": pe,
                    "rev_g": rev_g,
                    "upside_pct": upside_pct,
                    "analyst_rating": rec_key.title(),
                    "rsi": rsi,
                    "ema20": ema20,
                    "score": min(99, max(40, score)),
                    "macro_note": macro_note,
                    "theme": c["theme"],
                })

            cached_pool.sort(key=lambda x: x["score"], reverse=True)
            try:
                with open(FUNDAMENTAL_CACHE_FILE, "w") as f:
                    json.dump({"ts": now, "items": cached_pool}, f)
            except Exception:
                pass

        filtered = [item for item in cached_pool if item["symbol"] not in held_set]
        return filtered[:top_n]
