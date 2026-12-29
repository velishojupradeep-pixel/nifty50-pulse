"""
1% Weekly NIFTY 50 Index Option Selling System.
Computes regime gating (VIX, ADX, SuperTrend), position sizing with cash reserve,
live 4-leg Defined-Risk Iron Condor / Skewed Condor strikes from NSE option chain,
profit-booking targets, and mechanical adjustment triggers.
"""

from typing import Dict, Any, List, Optional, Tuple
from core.positions import NIFTY_LOT_SIZE


class WeeklyNiftySystem:
    """Builds a systematic, defined-risk 1% weekly NIFTY option-selling plan."""

    @staticmethod
    def _get_leg(strikes_map: Dict[Any, Any], strike: int, opt_type: str) -> Tuple[int, float, float, int]:
        """Returns (strike, ltp, iv, oi) for closest available strike in live chain."""
        for offset in (0, 50, -50, 100, -100):
            k = int(strike + offset)
            row = strikes_map.get(k) or strikes_map.get(str(k))
            if row:
                ltp = float(row.get("ce_ltp" if opt_type == "CE" else "pe_ltp", 0.0) or 0.0)
                iv = float(row.get("ce_iv" if opt_type == "CE" else "pe_iv", 0.0) or 0.0)
                oi = int(row.get("ce_oi" if opt_type == "CE" else "pe_oi", 0) or 0)
                if ltp > 0:
                    return k, round(ltp, 2), round(iv, 1), oi
        return int(strike), 0.0, 0.0, 0

    def build_weekly_plan(
        self,
        capital: float,
        target_pct: float,
        max_loss_pct: float,
        reserve_pct: float,
        wing_width: int,
        spot: float,
        curr_chain: Dict[str, Any],
        advisor: Dict[str, Any],
        tech_data: Dict[str, Any],
        macro_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Generates a complete, live-priced 1% weekly NIFTY Iron Condor plan."""
        vix = float((macro_data or {}).get("rates", {}).get("vix", {}).get("price", 14.0) or 14.0)
        adx = float((tech_data or {}).get("adx", {}).get("value", 20.0) or 20.0)
        supertrend = (tech_data or {}).get("supertrend", {}).get("signal", "Neutral")
        bias = (advisor or {}).get("bias", "Neutral")

        # 1. Regime Gate & Sizing Multiplier
        regime_notes: List[str] = []
        size_mult = 1.0
        if vix < 11.5:
            size_mult = 0.5
            regime_level = "CAUTION (Low VIX)"
            regime_color = "#d97706"
            regime_notes.append(f"India VIX ({vix:.2f}) is low; premiums are thin — deploy 50% size.")
        elif vix > 19.5:
            size_mult = 0.7
            regime_level = "CAUTION (High VIX)"
            regime_color = "#ff9800"
            regime_notes.append(f"India VIX ({vix:.2f}) is elevated; widen strikes and keep extra margin buffer.")
        else:
            regime_level = "GO (Optimal VIX)"
            regime_color = "#059669"
            regime_notes.append(f"India VIX ({vix:.2f}) is in the ideal 11.5–19.5 option-seller corridor.")

        # Structure Skew based on ADX + SuperTrend + Heavyweights
        if adx >= 25.0 and "Bullish" in supertrend:
            structure_mode = "Bull-Skewed Iron Condor"
            ce_dist_mult, pe_dist_mult = 1.45, 1.05
            regime_notes.append(f"ADX ({adx:.1f}) + {supertrend}: push Call wing wider, collect more Put credit.")
        elif adx >= 25.0 and "Bearish" in supertrend:
            structure_mode = "Bear-Skewed Iron Condor"
            ce_dist_mult, pe_dist_mult = 1.05, 1.45
            regime_notes.append(f"ADX ({adx:.1f}) + {supertrend}: push Put wing wider, collect more Call credit.")
        elif "Bullish" in bias:
            structure_mode = "Mild Bull-Skewed Condor"
            ce_dist_mult, pe_dist_mult = 1.30, 1.15
        elif "Bearish" in bias:
            structure_mode = "Mild Bear-Skewed Condor"
            ce_dist_mult, pe_dist_mult = 1.15, 1.30
        else:
            structure_mode = "Symmetric Iron Condor"
            ce_dist_mult, pe_dist_mult = 1.25, 1.25
            regime_notes.append(f"ADX ({adx:.1f}) is range-bound — symmetric 15–18 delta Iron Condor favored.")

        # 2. Capital & Margin Sizing
        deployable_cap = capital * (1.0 - reserve_pct / 100.0) * size_mult
        est_margin_per_lot = 68000.0 + (wing_width - 200) * 60.0
        recommended_lots = max(1, int(deployable_cap // est_margin_per_lot))
        deployed_margin = recommended_lots * est_margin_per_lot
        reserve_cash = max(0.0, capital - deployed_margin)

        # 3. Live Strike Selection from curr_chain
        strikes_map = (curr_chain or {}).get("strikes_map", {})
        expiry = (curr_chain or {}).get("expiry", (advisor or {}).get("curr", {}).get("expiry_date", ""))
        dte = int((advisor or {}).get("curr", {}).get("dte", 4) or 4)
        atm = int(round(spot / 50.0) * 50) if spot > 0 else 25500

        # Expected move proxy from ATM straddle or ~1.2% weekly
        atm_straddle = float((curr_chain or {}).get("atm_straddle", 0.0) or 0.0)
        base_move = max(200.0, atm_straddle * 0.85) if atm_straddle > 0 else max(250.0, spot * 0.012)
        if vix > 19.5:
            base_move *= 1.15

        raw_sell_ce = int(round((spot + base_move * ce_dist_mult) / 50.0) * 50)
        raw_sell_pe = int(round((spot - base_move * pe_dist_mult) / 50.0) * 50)
        raw_sell_ce = max(atm + 150, raw_sell_ce)
        raw_sell_pe = min(atm - 150, raw_sell_pe)

        sell_ce_k, sell_ce_ltp, sell_ce_iv, sell_ce_oi = self._get_leg(strikes_map, raw_sell_ce, "CE")
        sell_pe_k, sell_pe_ltp, sell_pe_iv, sell_pe_oi = self._get_leg(strikes_map, raw_sell_pe, "PE")
        buy_ce_k, buy_ce_ltp, _, _ = self._get_leg(strikes_map, sell_ce_k + wing_width, "CE")
        buy_pe_k, buy_pe_ltp, _, _ = self._get_leg(strikes_map, sell_pe_k - wing_width, "PE")

        ce_spread_credit = max(0.0, round(sell_ce_ltp - buy_ce_ltp, 2))
        pe_spread_credit = max(0.0, round(sell_pe_ltp - buy_pe_ltp, 2))
        net_credit_pts = round(ce_spread_credit + pe_spread_credit, 2)

        total_qty = recommended_lots * NIFTY_LOT_SIZE
        max_profit_rs = round(net_credit_pts * total_qty, 0)
        profit_book_target_pts = round(net_credit_pts * 0.65, 2)
        profit_book_target_rs = round(profit_book_target_pts * total_qty, 0)

        target_weekly_rs = round(capital * (target_pct / 100.0), 0)
        hard_sl_rs = round(capital * (max_loss_pct / 100.0), 0)

        actual_wing_ce = max(50, buy_ce_k - sell_ce_k)
        actual_wing_pe = max(50, sell_pe_k - buy_pe_k)
        max_wing_loss_pts = max(actual_wing_ce, actual_wing_pe) - net_credit_pts
        capped_max_loss_rs = round(max(0.0, max_wing_loss_pts) * total_qty, 0)

        est_roi_on_capital = round((profit_book_target_rs / max(capital, 1.0)) * 100.0, 2)
        est_max_roi_on_capital = round((max_profit_rs / max(capital, 1.0)) * 100.0, 2)

        lower_be = round(sell_pe_k - net_credit_pts, 1)
        upper_be = round(sell_ce_k + net_credit_pts, 1)

        legs = [
            {"side": "SELL", "type": "CE", "strike": sell_ce_k, "expiry": expiry, "lots": recommended_lots, "entry_price": sell_ce_ltp},
            {"side": "BUY", "type": "CE", "strike": buy_ce_k, "expiry": expiry, "lots": recommended_lots, "entry_price": buy_ce_ltp},
            {"side": "SELL", "type": "PE", "strike": sell_pe_k, "expiry": expiry, "lots": recommended_lots, "entry_price": sell_pe_ltp},
            {"side": "BUY", "type": "PE", "strike": buy_pe_k, "expiry": expiry, "lots": recommended_lots, "entry_price": buy_pe_ltp},
        ]

        return {
            "expiry": expiry,
            "dte": dte,
            "regime_level": regime_level,
            "regime_color": regime_color,
            "regime_notes": regime_notes,
            "structure_mode": structure_mode,
            "recommended_lots": recommended_lots,
            "total_qty": total_qty,
            "deployed_margin": round(deployed_margin, 0),
            "reserve_cash": round(reserve_cash, 0),
            "net_credit_pts": net_credit_pts,
            "max_profit_rs": max_profit_rs,
            "profit_book_target_pts": profit_book_target_pts,
            "profit_book_target_rs": profit_book_target_rs,
            "target_weekly_rs": target_weekly_rs,
            "hard_sl_rs": hard_sl_rs,
            "capped_max_loss_rs": capped_max_loss_rs,
            "est_roi_on_capital": est_roi_on_capital,
            "est_max_roi_on_capital": est_max_roi_on_capital,
            "lower_be": lower_be,
            "upper_be": upper_be,
            "safe_zone_pts": round(upper_be - lower_be, 0),
            "ce_sl_trigger": round(sell_ce_ltp * 1.75, 1),
            "pe_sl_trigger": round(sell_pe_ltp * 1.75, 1),
            "legs": legs,
            "sell_ce_oi": sell_ce_oi,
            "sell_pe_oi": sell_pe_oi,
        }
