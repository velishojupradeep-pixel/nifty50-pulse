"""
NIFTY 50 Option Radar & Volume Tracker
Streamlit Application tailored for Active Option Sellers.
"""

import time
import json
import base64
import urllib.parse
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from streamlit_autorefresh import st_autorefresh
from streamlit_cookies_controller import CookieController

from data.manager import DataManager
from core.engine import AnalyticsEngine
from core.technicals import TechnicalAnalyzer
from core.macro import MacroEventsProvider
from core.positions import PositionManager, NIFTY_LOT_SIZE
from core.auth import SupabaseAuthClient
from core.zerodha import (
    get_kite_credentials,
    fetch_kite_positions,
    fetch_kite_holdings,
    exchange_request_token,
    parse_kite_csv,
    parse_kite_holdings_csv,
)
from core.portfolio_stocks import StockPortfolioAnalyzer
from core.weekly_system import WeeklyNiftySystem
from core.gemini_advisor import (
    AI_PROVIDERS,
    get_provider_api_key,
    build_market_context,
    ask_ai_strategist,
)
from utils.formatting import (
    format_inr,
    format_volume,
    create_point_contribution_chart,
    create_heavyweights_tug_of_war_chart,
    create_sector_contribution_chart,
    create_volume_surge_chart,
)

# Page configuration
st.set_page_config(
    page_title="NIFTY 50 Option Seller Radar",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Custom Styling for Modern Institutional Light Fintech UI
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

    html, body, [class*="css"] {
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    }

    /* Clean Spacing & Tabular Numbers for Prices */
    .block-container {
        padding-top: 1.5rem !important;
        padding-bottom: 2.5rem !important;
        max-width: 1400px;
    }
    .metric-val, .strike-leg-val {
        font-variant-numeric: tabular-nums;
    }

    /* Workspace Tabs */
    .stTabs [data-baseweb="tab-list"] {
        gap: 8px;
        background-color: #ffffff;
        padding: 6px 8px;
        border-radius: 10px;
        border: 1px solid #e2e8f0;
        box-shadow: 0 1px 4px rgba(15, 23, 42, 0.03);
    }
    .stTabs [data-baseweb="tab"] {
        border-radius: 8px;
        padding: 8px 16px;
        font-weight: 600;
        color: #475569;
    }
    .stTabs [aria-selected="true"] {
        background-color: #eff6ff !important;
        color: #1d4ed8 !important;
    }

    /* Metric Cards */
    .metric-container {
        background-color: #ffffff;
        box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        padding: 14px 18px;
        margin-bottom: 12px;
    }
    .metric-label {
        color: #64748b;
        font-size: 0.78rem;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.5px;
    }
    .metric-val {
        font-size: 1.55rem;
        font-weight: 800;
        color: #0f172a;
        margin: 4px 0;
    }
    .metric-sub {
        font-size: 0.84rem;
        font-weight: 600;
    }
    .pos-val { color: #16a34a !important; }
    .neg-val { color: #dc2626 !important; }
    .neutral-val { color: #64748b !important; }

    /* Regime Callout Banner */
    .regime-box {
        border-radius: 10px;
        padding: 16px 20px;
        margin: 10px 0 18px 0;
        border: 1px solid #e2e8f0;
        border-left: 6px solid;
        box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
    }
    .regime-green {
        background-color: #f0fdf4;
        border-color: #16a34a;
    }
    .regime-red {
        background-color: #fef2f2;
        border-color: #dc2626;
    }
    .regime-orange {
        background-color: #fffbeb;
        border-color: #d97706;
    }

    /* Strike Recommendation Cards */
    .strike-card {
        background-color: #ffffff;
        box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        padding: 16px 18px;
        margin-bottom: 14px;
    }
    .strike-title {
        font-size: 1.1rem;
        font-weight: 700;
        color: #0f172a;
        margin-bottom: 4px;
        display: flex;
        justify-content: space-between;
        align-items: center;
    }
    .strike-leg-box {
        background-color: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 8px;
        padding: 12px 14px;
        margin: 8px 0;
        border-left: 4px solid #16a34a;
    }
    .strike-leg-box.pe {
        border-left: 4px solid #dc2626;
    }
    .strike-leg-val {
        font-size: 1.3rem;
        font-weight: 800;
        color: #0f172a;
    }
    .breakeven-corridor {
        background: linear-gradient(90deg, rgba(220,38,38,0.08) 0%, rgba(22,163,74,0.08) 50%, rgba(220,38,38,0.08) 100%);
        border: 1px solid #e2e8f0;
        border-radius: 8px;
        padding: 10px 14px;
        text-align: center;
        margin-top: 10px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


data_manager = DataManager()
analytics_engine = AnalyticsEngine()
tech_analyzer = TechnicalAnalyzer()
macro_provider = MacroEventsProvider()
auth_client = SupabaseAuthClient()
pos_manager = PositionManager()

if "auth_session" not in st.session_state:
    st.session_state["auth_session"] = None

cookie_ctrl = CookieController(key="nifty_cookies")


def _encode_cookie_session(sess: dict) -> str:
    payload = {
        "u": sess.get("user_id", ""),
        "e": sess.get("email", ""),
        "a": sess.get("access_token", ""),
        "r": sess.get("refresh_token", ""),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_cookie_session(raw_val: str) -> dict:
    try:
        if not raw_val:
            return {}
        unquoted = urllib.parse.unquote(str(raw_val).strip())
        data = json.loads(base64.urlsafe_b64decode(unquoted.encode("ascii")).decode("utf-8"))
        if isinstance(data, dict) and (data.get("a") or data.get("r")):
            return {
                "user_id": data.get("u", ""),
                "email": data.get("e", ""),
                "access_token": data.get("a", ""),
                "refresh_token": data.get("r", ""),
            }
    except Exception:
        pass
    return {}


# Auto-restore Supabase session from browser cookie after a full page refresh
if (
    st.session_state["auth_session"] is None
    and not st.session_state.get("just_signed_out", False)
    and auth_client.is_configured()
):
    raw_sess = cookie_ctrl.get("nifty_pulse_session")
    if not raw_sess:
        try:
            raw_sess = st.context.cookies.get("nifty_pulse_session", "")
        except Exception:
            raw_sess = ""

    parsed_sess = _decode_cookie_session(raw_sess) if raw_sess else {}

    restored_sess = None
    if parsed_sess.get("access_token"):
        ok_u, u_info = auth_client.get_user(parsed_sess["access_token"])
        if ok_u and u_info:
            restored_sess = {
                "user_id": u_info["user_id"],
                "email": u_info.get("email") or parsed_sess.get("email", ""),
                "access_token": parsed_sess["access_token"],
                "refresh_token": parsed_sess.get("refresh_token", ""),
            }

    if not restored_sess and parsed_sess.get("refresh_token"):
        ok_rf, rf_sess = auth_client.refresh_session(parsed_sess["refresh_token"])
        if ok_rf and rf_sess:
            restored_sess = rf_sess
            st.session_state["pending_cookie_op"] = _encode_cookie_session(rf_sess)

    if restored_sess:
        st.session_state["auth_session"] = restored_sess
        st.session_state["active_positions"] = pos_manager.load_positions(
            user_id=restored_sess["user_id"], access_token=restored_sess["access_token"]
        )

if st.session_state.get("just_signed_out"):
    st.session_state["just_signed_out"] = False

# Flush any pending browser cookie update from Sign In / Sign Out / Refresh
if "pending_cookie_op" in st.session_state:
    cookie_tok = st.session_state.pop("pending_cookie_op")
    if cookie_tok:
        cookie_ctrl.set(
            "nifty_pulse_session",
            cookie_tok,
            path="/",
            max_age=2592000,
            same_site="lax",
        )
    else:
        try:
            if cookie_ctrl.get("nifty_pulse_session") is not None:
                cookie_ctrl.remove("nifty_pulse_session", path="/", same_site="lax")
        except Exception:
            pass

# Restore Zerodha Kite credentials & daily access token from cookie / st.secrets
if "kite_initialized" not in st.session_state:
    st.session_state["kite_initialized"] = True
    sec_k, sec_s, sec_t = get_kite_credentials()
    raw_kite_cookie = cookie_ctrl.get("nifty_kite_cfg")
    if raw_kite_cookie:
        try:
            kc = json.loads(base64.urlsafe_b64decode(str(raw_kite_cookie).encode("ascii")).decode("utf-8"))
            st.session_state.setdefault("kite_api_key", kc.get("k", "") or sec_k)
            st.session_state.setdefault("kite_api_secret", kc.get("s", "") or sec_s)
            st.session_state.setdefault("kite_access_token", kc.get("t", "") or sec_t)
            st.session_state.setdefault("kite_auto_sync", bool(kc.get("a", True)))
        except Exception:
            pass
    if sec_k and not st.session_state.get("kite_api_key"):
        st.session_state["kite_api_key"] = sec_k
    if sec_s and not st.session_state.get("kite_api_secret"):
        st.session_state["kite_api_secret"] = sec_s
    if sec_t and not st.session_state.get("kite_access_token"):
        st.session_state["kite_access_token"] = sec_t
    st.session_state.setdefault("kite_auto_sync", True)


def _save_kite_cookie():
    payload = json.dumps(
        {
            "k": st.session_state.get("kite_api_key", ""),
            "s": st.session_state.get("kite_api_secret", ""),
            "t": st.session_state.get("kite_access_token", ""),
            "a": bool(st.session_state.get("kite_auto_sync", True)),
        },
        separators=(",", ":"),
    ).encode("utf-8")
    st.session_state["pending_kite_cookie"] = base64.urlsafe_b64encode(payload).decode("ascii")


# Intercept Zerodha Kite 1-Click Login Redirect (?request_token=...)
try:
    _qp_req_token = st.query_params.get("request_token", "")
except Exception:
    _qp_req_token = ""

if _qp_req_token:
    k_key, k_sec, _ = get_kite_credentials(
        st.session_state.get("kite_api_key", ""),
        st.session_state.get("kite_api_secret", ""),
    )
    if k_key and k_sec:
        ok_ex, msg_ex, new_tok = exchange_request_token(k_key, k_sec, _qp_req_token)
        if ok_ex and new_tok:
            st.session_state["kite_api_key"] = k_key
            st.session_state["kite_api_secret"] = k_sec
            st.session_state["kite_access_token"] = new_tok
            st.session_state["kite_just_connected"] = True
            st.session_state["kite_last_sync_ts"] = 0.0
            _save_kite_cookie()
        else:
            st.session_state["kite_sync_error"] = msg_ex
    else:
        st.session_state["kite_sync_error"] = (
            "Received Kite request_token, but API Key / API Secret is missing. "
            "Save your API Key & Secret once below, then click 1-Click Login again."
        )
    try:
        st.query_params.clear()
    except Exception:
        pass

if "pending_kite_cookie" in st.session_state:
    k_cook_val = st.session_state.pop("pending_kite_cookie")
    if k_cook_val:
        cookie_ctrl.set("nifty_kite_cfg", k_cook_val, path="/", max_age=2592000, same_site="lax")

# --- SIDEBAR CONFIGURATION ---
st.sidebar.title("⚙️ Trading Desk Controls")
theme_mode = st.sidebar.radio("🎨 Appearance", ["Light", "Dark"], horizontal=True, key="ui_theme_mode")
if theme_mode == "Dark":
    st.markdown(
        """
        <style>
        .stApp, [data-testid="stAppViewContainer"], [data-testid="stHeader"] {
            background-color: #0e1117 !important;
            color: #eaecef !important;
        }
        [data-testid="stSidebar"], [data-testid="stSidebarContent"] {
            background-color: #131722 !important;
            color: #eaecef !important;
        }
        .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp p, .stApp label, .stApp span, .stApp div {
            color: #eaecef;
        }
        .stTabs [data-baseweb="tab-list"] {
            background-color: #131722 !important;
            border-color: #2a2e39 !important;
        }
        .stTabs [data-baseweb="tab"] {
            color: #94a3b8 !important;
        }
        .stTabs [aria-selected="true"] {
            background-color: #1e293b !important;
            color: #60a5fa !important;
        }
        .metric-container, .strike-card {
            background-color: #131722 !important;
            border-color: #2a2e39 !important;
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.35) !important;
        }
        .strike-leg-box {
            background-color: #1a1e29 !important;
            border-color: #2a2e39 !important;
        }
        .regime-green { background-color: rgba(22, 163, 74, 0.14) !important; }
        .regime-red { background-color: rgba(220, 38, 38, 0.14) !important; }
        .regime-orange { background-color: rgba(217, 119, 6, 0.14) !important; }
        .regime-box, .regime-box *, .breakeven-corridor, .breakeven-corridor * {
            color: #f1f5f9 !important;
        }
        [data-testid="stAlert"] {
            background-color: #1e293b !important;
            color: #f1f5f9 !important;
            border: 1px solid #334155 !important;
        }
        [data-testid="stAlert"] * { color: #f1f5f9 !important; }
        [data-baseweb="select"] > div, [data-baseweb="input"] > div, input, textarea {
            background-color: #1e293b !important;
            color: #f1f5f9 !important;
            border-color: #334155 !important;
        }
        button[kind="secondary"], [data-testid="stBaseButton-secondary"] {
            background-color: #1e293b !important;
            color: #f1f5f9 !important;
            border-color: #334155 !important;
        }
        .metric-val, .strike-title, .strike-leg-val { color: #f8fafc !important; }
        .metric-label { color: #94a3b8 !important; }
        [style*="color: #0f172a"], [style*="color:#0f172a"] { color: #f1f5f9 !important; }
        [style*="color: #334155"], [style*="color:#334155"] { color: #cbd5e1 !important; }
        [style*="color: #64748b"], [style*="color:#64748b"] { color: #94a3b8 !important; }
        [style*="background: #f8fafc"], [style*="background-color: #f8fafc"],
        [style*="background: #f1f5f9"], [style*="background-color: #f1f5f9"],
        [style*="background: #eef2f6"] {
            background: #1a1e29 !important;
            background-color: #1a1e29 !important;
            border-color: #2a2e39 !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

# User Account & Cloud Sync (Supabase)
with st.sidebar.expander("🔐 User Account (Cloud Sync)", expanded=st.session_state["auth_session"] is None):
    if not auth_client.is_configured():
        st.caption(
            "Cloud login not configured yet. Add `SUPABASE_URL` & `SUPABASE_ANON_KEY` "
            "to `.streamlit/secrets.toml` (or Streamlit Cloud Secrets) to enable per-user login."
        )
    elif st.session_state["auth_session"]:
        sess = st.session_state["auth_session"]
        st.success(f"☁️ Signed in as **{sess['email']}**")
        ac1, ac2 = st.columns(2)
        with ac1:
            if st.button("🔄 Sync", key="sb_sync_pos", use_container_width=True):
                st.session_state["active_positions"] = pos_manager.load_positions(
                    user_id=sess["user_id"], access_token=sess["access_token"]
                )
                st.rerun()
        with ac2:
            if st.button("🚪 Sign Out", key="sb_signout", use_container_width=True):
                auth_client.sign_out(sess.get("access_token"))
                st.session_state["auth_session"] = None
                st.session_state["just_signed_out"] = True
                st.session_state["pending_cookie_op"] = ""
                st.session_state["active_positions"] = pos_manager.load_positions()
                st.rerun()
    else:
        auth_tab1, auth_tab2, auth_tab3 = st.tabs(["Sign In", "Sign Up", "Reset"])
        with auth_tab1:
            with st.form("sb_login_form"):
                l_email = st.text_input("Email", key="login_email")
                l_pass = st.text_input("Password", type="password", key="login_pass")
                do_login = st.form_submit_button("Sign In", use_container_width=True)
                if do_login:
                    ok, msg, sess = auth_client.sign_in(l_email, l_pass)
                    if ok and sess:
                        st.session_state["auth_session"] = sess
                        st.session_state["pending_cookie_op"] = _encode_cookie_session(sess)
                        st.session_state["active_positions"] = pos_manager.load_positions(
                            user_id=sess["user_id"], access_token=sess["access_token"]
                        )
                        st.rerun()
                    else:
                        st.error(msg)
        with auth_tab2:
            with st.form("sb_signup_form"):
                s_email = st.text_input("Email", key="signup_email")
                s_pass = st.text_input("Password (min 6 chars)", type="password", key="signup_pass")
                do_signup = st.form_submit_button("Create Account", use_container_width=True)
                if do_signup:
                    ok, msg, sess = auth_client.sign_up(s_email, s_pass)
                    if ok and sess:
                        st.session_state["auth_session"] = sess
                        st.session_state["pending_cookie_op"] = _encode_cookie_session(sess)
                        st.session_state["active_positions"] = pos_manager.load_positions(
                            user_id=sess["user_id"], access_token=sess["access_token"]
                        )
                        st.rerun()
                    elif ok:
                        st.success(msg)
                    else:
                        st.error(msg)
        with auth_tab3:
            with st.form("sb_reset_form"):
                r_email = st.text_input("Account Email", key="reset_email")
                do_reset = st.form_submit_button("Send Reset Link", use_container_width=True)
                if do_reset:
                    ok, msg = auth_client.send_password_reset(r_email)
                    if ok:
                        st.success(msg)
                    else:
                        st.error(msg)

# Strike Selection & IV Controls
st.sidebar.subheader("🎯 Option Seller Parameters")
custom_iv = st.sidebar.slider(
    "NIFTY ATM Implied Volatility (IV %)",
    min_value=9.0,
    max_value=25.0,
    value=13.5,
    step=0.5,
    help="Used to compute dynamic 1-SD expected moves and delta strike boundaries.",
)

# Auto-refresh selector
auto_refresh = st.sidebar.checkbox("Auto-Refresh Feed", value=True)
refresh_interval = st.sidebar.select_slider(
    "Refresh Interval",
    options=[10, 15, 30, 60, 120],
    value=30,
    format_func=lambda x: f"{x} seconds",
)

if auto_refresh:
    # Trigger periodic rerun
    st_autorefresh(interval=refresh_interval * 1000, key="nifty_refresh")

# Data Source Selector
data_source_mode = st.sidebar.selectbox(
    "Data Source Mode",
    ["Auto (Recommended)", "NSE Live", "Yahoo Finance", "Simulated Replay"],
    index=0,
    help="Auto tries official NSE endpoints first, then Yahoo Finance, then fallback replay.",
)

# Fetch Data
with st.spinner("Fetching live constituent data & official NSE option chain..."):
    source_choice = (
        "Auto" if data_source_mode.startswith("Auto") else data_source_mode
    )
    df_raw, nifty_meta, source_used = data_manager.fetch_live_data(
        source_preference=source_choice
    )
    avg_volumes = data_manager.get_average_volumes()
    
    # Fetch live Option Chain directly from NSE India (nseindia.com/option-chain)
    curr_chain, next_chain, official_expiries = (
        data_manager.get_live_option_chains()
    )

    # Fetch live GIFT NIFTY from NSE IX with fallback
    gift_nifty = (
        data_manager.get_gift_nifty()
        if hasattr(data_manager, "get_gift_nifty")
        else {}
    )
    
    market = analytics_engine.process_market_data(
        df_raw,
        nifty_meta,
        avg_volumes,
        custom_iv=custom_iv,
        curr_chain=curr_chain,
        next_chain=next_chain,
        official_expiries=official_expiries,
    )

st.sidebar.caption(f"**Connected Feed**: `{source_used}`")
st.sidebar.caption(f"**Last Sync**: {time.strftime('%H:%M:%S')}")

# Manual Refresh Button
if st.sidebar.button("🔄 Sync Now", use_container_width=True):
    st.rerun()

st.sidebar.markdown("---")
# Broker API Connection Drawer
with st.sidebar.expander("🔌 Connect Broker API (Zerodha / Dhan)"):
    st.caption("Connect Zerodha Kite Connect to sync your live positions.")
    broker_select = st.selectbox("Broker", ["Zerodha Kite Connect", "DhanHQ", "Fyers API"])
    api_key_input = st.text_input(
        "API Key", value=st.session_state.get("kite_api_key", ""), type="password"
    )
    api_secret_input = st.text_input(
        "Access Token", value=st.session_state.get("kite_access_token", ""), type="password"
    )
    if st.button("Save Broker Credentials"):
        st.session_state["kite_api_key"] = api_key_input.strip()
        st.session_state["kite_access_token"] = api_secret_input.strip()
        st.success("Broker credentials saved for this session.")

# --- TOP HEADER: NIFTY 50 SNAPSHOT ---
n_meta = market["nifty_meta"]
ltp = n_meta.get("lastPrice", 0.0)
change = n_meta.get("change", 0.0)
p_change = n_meta.get("pChange", 0.0)
color_class = "pos-val" if change >= 0 else "neg-val"
sign = "+" if change >= 0 else ""

# Technical Indicators Summary for Option Sellers
tech_data = tech_analyzer.get_technical_summary(
    spot=ltp,
    prev_close=n_meta.get("previousClose", ltp),
    day_high=n_meta.get("dayHigh", None),
    day_low=n_meta.get("dayLow", None),
    day_open=n_meta.get("open", None),
)

# Global Macro & Market Events for Option Sellers
macro_data = macro_provider.get_macro_dashboard()

st.markdown(
    """
    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
        <div>
            <h1 style="margin: 0; padding: 0; font-size: 2.2rem; color: #0f172a;">⚡ NIFTY 50 Pulse & Option Seller Radar</h1>
            <div style="color: #64748b; font-size: 0.95rem; margin-top: 2px;">
                Real-time constituent weightage tracker, index point contribution, heavyweight alignment, and live NSE Option Chain.
            </div>
        </div>
        <div>
            <a href="https://www.nseindia.com/option-chain" target="_blank" style="background: #1976d2; color: #ffffff; text-decoration: none; padding: 8px 16px; border-radius: 6px; font-weight: 600; font-size: 0.88rem; display: inline-flex; align-items: center; gap: 6px; box-shadow: 0 2px 8px rgba(0,0,0,0.4);">
                🌐 Open Official NSE Option Chain ↗
            </a>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

# GIFT Nifty metrics calculation
gift_price = gift_nifty.get("lastPrice", ltp)
gift_change = gift_nifty.get("change", 0.0)
gift_pct = gift_nifty.get("pChange", 0.0)
gift_color = "pos-val" if gift_change >= 0 else "neg-val"
gift_sign = "+" if gift_change >= 0 else ""

# Spread / Gap vs Nifty 50 Spot
spread = round(gift_price - ltp, 1)
spread_sign = "+" if spread >= 0 else ""
if spread > 15:
    spread_desc = f"<span class='pos-val'>{spread_sign}{spread:,.1f} Premium (Gap-Up)</span>"
elif spread < -15:
    spread_desc = f"<span class='neg-val'>{spread_sign}{spread:,.1f} Discount (Gap-Down)</span>"
else:
    spread_desc = f"<span class='neutral-val'>{spread_sign}{spread:,.1f} Par (Flat)</span>"

col_gift, col1, col2, col3, col4, col5 = st.columns([1.15, 1.15, 1.0, 1.0, 1.1, 1.0])

with col_gift:
    st.markdown(
        f"""
        <div class="metric-container">
            <div class="metric-label" style="display: flex; justify-content: space-between;">
                <span>GIFT NIFTY</span>
                <span style="font-size: 0.7rem; color: #2563eb;">NSE IX</span>
            </div>
            <div class="metric-val">{gift_price:,.2f}</div>
            <div class="metric-sub {gift_color}">{gift_sign}{gift_change:,.1f} ({gift_sign}{gift_pct:.2f}%)</div>
            <div style="font-size: 0.75rem; margin-top: 2px;">Spread: {spread_desc}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

with col1:
    st.markdown(
        f"""
        <div class="metric-container">
            <div class="metric-label">NIFTY 50 SPOT</div>
            <div class="metric-val">{ltp:,.2f}</div>
            <div class="metric-sub {color_class}">{sign}{change:,.2f} ({sign}{p_change:.2f}%)</div>
            <div style="font-size: 0.75rem; color: #64748b; margin-top: 2px;">Prev: {n_meta.get('previousClose', ltp):,.1f}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

with col2:
    adv = n_meta.get("advances", 0)
    dec = n_meta.get("declines", 0)
    unch = n_meta.get("unchanged", 0)
    st.markdown(
        f"""
        <div class="metric-container">
            <div class="metric-label">MARKET BREADTH</div>
            <div class="metric-val"><span class="pos-val">{adv}</span> : <span class="neg-val">{dec}</span></div>
            <div class="metric-sub neutral-val">{unch} Unchanged | Ratio: {(adv/max(dec,1)):.2f}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

with col3:
    b_wt = n_meta.get("bullish_weight", 0.0)
    br_wt = n_meta.get("bearish_weight", 0.0)
    st.markdown(
        f"""
        <div class="metric-container">
            <div class="metric-label">WEIGHTED BREADTH</div>
            <div class="metric-val"><span class="pos-val">{b_wt:.1f}%</span> : <span class="neg-val">{br_wt:.1f}%</span></div>
            <div class="metric-sub neutral-val">Bull vs Bear Weight</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

with col4:
    regime = market["regime"]
    regime_score = regime.get("score", 0.0)
    score_sign = "+" if regime_score >= 0 else ""
    st.markdown(
        f"""
        <div class="metric-container">
            <div class="metric-label">ALIGNMENT METER</div>
            <div class="metric-val">{score_sign}{regime_score:.1f} / 100</div>
            <div class="metric-sub">{regime.get('badge')}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

with col5:
    top5_pts = regime.get("top5_points", 0.0)
    t5_sign = "+" if top5_pts >= 0 else ""
    t5_class = "pos-val" if top5_pts >= 0 else "neg-val"
    st.markdown(
        f"""
        <div class="metric-container">
            <div class="metric-label">TOP 5 POINTS PULL</div>
            <div class="metric-val {t5_class}">{t5_sign}{top5_pts:.1f} pts</div>
            <div class="metric-sub neutral-val">Total: {regime.get('total_points', 0.0):+.1f} pts</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# --- SECTION 1: OPTION SELLER MARKET VERDICT & RECOMMENDED STRIKES ---
advisor = market["advisor"]
verdict = advisor["verdict"]
curr_rec = advisor["current_expiry"]
next_rec = advisor["upcoming_expiry"]

ws_tab1, ws_tab2, ws_tab3, ws_tab4 = st.tabs([
    "🎯 Option Desk & 1% Weekly System",
    "💼 My Positions & AI Strategist",
    "📊 Technicals, Macro & Market Internals",
    "📈 Kite Stock Portfolio (3-Yr)",
])

with ws_tab1:
    st.subheader("🎯 Market Verdict & Recommended Strike Positions")
    st.caption(
        f"Algorithmic option-selling playbook derived from constituent weight alignment, 1-SD expected moves (±{advisor['expected_move_curr']:.0f} pts), "
        f"and ATM IV ({advisor['iv_used']:.1f}%)."
    )

    # Verdict Callout Banner
    box_class = (
        "regime-green"
        if verdict["tone"] == "success"
        else ("regime-red" if verdict["tone"] == "danger" else "regime-orange")
    )

    st.markdown(
        f"""
        <div class="regime-box {box_class}">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                <h3 style="margin: 0; color: #0f172a;">{verdict['badge']}</h3>
                <span style="font-size: 0.9rem; color: #334155; background: #f1f5f9; border: 1px solid #e2e8f0; padding: 4px 10px; border-radius: 4px;">
                    ATM Strike: <b>{advisor['atm_strike']}</b> | Expected Move: <b>±{advisor['expected_move_curr']:.0f} pts</b>
                </span>
            </div>
            <div style="font-size: 1.0rem; color: #0f172a; margin-bottom: 6px;">
                <b>Market Condition:</b> {verdict['summary']}
            </div>
            <div style="font-size: 0.95rem; color: #b45309; margin-bottom: 6px;">
                <b>💡 Recommended Playbook:</b> {verdict['action']}
            </div>
            <div style="font-size: 0.88rem; color: #b91c1c;">
                <b>⚠️ Risk Rule:</b> {verdict['danger_warning']}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Two Expiry Recommendation Columns
    rec_col1, rec_col2 = st.columns(2)

    live_badge_text = (
        f"🟢 Verified Live Data Direct from <a href='https://www.nseindia.com/option-chain' target='_blank' style='color: #2563eb; font-weight: 600; text-decoration: underline;'>NSE India Option Chain</a> ({advisor['nse_timestamp']})"
        if advisor.get("is_live_nse")
        else "⚡ Real-time Analytics Engine (NSE Baseline)"
    )
    st.markdown(
        f"""
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; background: #ffffff; box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04); padding: 10px 16px; border-radius: 6px; border: 1px solid #e2e8f0;">
            <span style="font-size: 0.85rem; color: #475569;">{live_badge_text} &nbsp;|&nbsp; Official Expiries directly from NSE</span>
            <a href="https://www.nseindia.com/option-chain" target="_blank" style="color: #2563eb; font-size: 0.85rem; font-weight: 600; text-decoration: none; display: inline-flex; align-items: center; gap: 4px;">
                🔗 Open nseindia.com/option-chain in new tab ↗
            </a>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with rec_col1:
        hedge_ce_note = f"(@ ₹{curr_rec['hedge_ce_ltp']:.1f})" if curr_rec['hedge_ce_ltp'] > 0 else "(Hedge)"
        hedge_pe_note = f"(@ ₹{curr_rec['hedge_pe_ltp']:.1f})" if curr_rec['hedge_pe_ltp'] > 0 else "(Hedge)"
        st.markdown(
            f"""
            <div class="strike-card">
                <div class="strike-title">
                    <span>⚡ CURRENT EXPIRY: {curr_rec['expiry_name']}</span>
                    <span style="font-size: 0.85rem; color: #059669; background: rgba(0,230,118,0.1); padding: 2px 8px; border-radius: 4px;">{curr_rec['strategy_bias']}</span>
                </div>
                <div style="color: #64748b; font-size: 0.9rem; margin-bottom: 12px;">
                    <b>Strategy:</b> {curr_rec['strategy_name']}
                </div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
                    <div class="strike-leg-box">
                        <div style="display: flex; justify-content: space-between;">
                            <span style="color: #16a34a; font-size: 0.8rem; font-weight: 700;">SELL CALL (CE)</span>
                            <span style="color: #059669; font-size: 0.85rem; font-weight: 700;">₹{curr_rec['ce_ltp']:.2f} LTP</span>
                        </div>
                        <div class="strike-leg-val">{curr_rec['sell_ce']} CE</div>
                        <div style="font-size: 0.78rem; color: #64748b; margin-top: 2px;">
                            +{curr_rec['ce_otm_pts']} pts (+{curr_rec['ce_otm_pct']}%) OTM | IV: {curr_rec['ce_iv']:.1f}%
                        </div>
                        <div style="font-size: 0.74rem; color: #475569; margin-top: 2px;">
                            OI: <b>{curr_rec['ce_oi']:,}</b>
                        </div>
                        <div style="font-size: 0.75rem; color: #2563eb; margin-top: 4px;">
                            🛡️ Buy <b>{curr_rec['hedge_ce']} CE</b> {hedge_ce_note}
                        </div>
                    </div>
                    <div class="strike-leg-box pe">
                        <div style="display: flex; justify-content: space-between;">
                            <span style="color: #ff3344; font-size: 0.8rem; font-weight: 700;">SELL PUT (PE)</span>
                            <span style="color: #ff5252; font-size: 0.85rem; font-weight: 700;">₹{curr_rec['pe_ltp']:.2f} LTP</span>
                        </div>
                        <div class="strike-leg-val">{curr_rec['sell_pe']} PE</div>
                        <div style="font-size: 0.78rem; color: #64748b; margin-top: 2px;">
                            -{curr_rec['pe_otm_pts']} pts (-{curr_rec['pe_otm_pct']}%) OTM | IV: {curr_rec['pe_iv']:.1f}%
                        </div>
                        <div style="font-size: 0.74rem; color: #475569; margin-top: 2px;">
                            OI: <b>{curr_rec['pe_oi']:,}</b>
                        </div>
                        <div style="font-size: 0.75rem; color: #2563eb; margin-top: 4px;">
                            🛡️ Buy <b>{curr_rec['hedge_pe']} PE</b> {hedge_pe_note}
                        </div>
                    </div>
                </div>
                <div class="breakeven-corridor">
                    <div style="font-size: 0.78rem; color: #64748b; display: flex; justify-content: space-between;">
                        <span>LIVE PREMIUM: <b style="color: #059669;">₹{curr_rec['total_premium']:.2f}</b></span>
                        <span>ATM Straddle: <b>₹{advisor['atm_straddle_curr']:.2f}</b></span>
                        <span>PCR: <b>{advisor['pcr']:.2f}</b> | Max Pain: <b>{advisor['max_pain']}</b></span>
                    </div>
                    <div style="font-size: 1.05rem; font-weight: 700; color: #0f172a; margin: 4px 0;">
                        {curr_rec['lower_breakeven']} &nbsp;⟵ &nbsp;<span style="color: #16a34a;">{curr_rec['safe_range_pts']} pts Safe Zone</span> &nbsp;⟶ &nbsp;{curr_rec['upper_breakeven']}
                    </div>
                </div>
                <div style="font-size: 0.76rem; color: #64748b; margin-top: 8px;">
                    <b>Adjustment Trigger:</b> {curr_rec['stop_loss_guideline']}
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with rec_col2:
        hedge_ce_note_next = f"(@ ₹{next_rec['hedge_ce_ltp']:.1f})" if next_rec['hedge_ce_ltp'] > 0 else "(Hedge)"
        hedge_pe_note_next = f"(@ ₹{next_rec['hedge_pe_ltp']:.1f})" if next_rec['hedge_pe_ltp'] > 0 else "(Hedge)"
        st.markdown(
            f"""
            <div class="strike-card">
                <div class="strike-title">
                    <span>🗓️ UPCOMING EXPIRY: {next_rec['expiry_name']}</span>
                    <span style="font-size: 0.85rem; color: #d97706; background: rgba(217, 119, 6, 0.12); padding: 2px 8px; border-radius: 4px;">{next_rec['strategy_bias']}</span>
                </div>
                <div style="color: #64748b; font-size: 0.9rem; margin-bottom: 12px;">
                    <b>Strategy:</b> {next_rec['strategy_name']}
                </div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px;">
                    <div class="strike-leg-box">
                        <div style="display: flex; justify-content: space-between;">
                            <span style="color: #16a34a; font-size: 0.8rem; font-weight: 700;">SELL CALL (CE)</span>
                            <span style="color: #059669; font-size: 0.85rem; font-weight: 700;">₹{next_rec['ce_ltp']:.2f} LTP</span>
                        </div>
                        <div class="strike-leg-val">{next_rec['sell_ce']} CE</div>
                        <div style="font-size: 0.78rem; color: #64748b; margin-top: 2px;">
                            +{next_rec['ce_otm_pts']} pts (+{next_rec['ce_otm_pct']}%) OTM | IV: {next_rec['ce_iv']:.1f}%
                        </div>
                        <div style="font-size: 0.74rem; color: #475569; margin-top: 2px;">
                            OI: <b>{next_rec['ce_oi']:,}</b>
                        </div>
                        <div style="font-size: 0.75rem; color: #2563eb; margin-top: 4px;">
                            🛡️ Buy <b>{next_rec['hedge_ce']} CE</b> {hedge_ce_note_next}
                        </div>
                    </div>
                    <div class="strike-leg-box pe">
                        <div style="display: flex; justify-content: space-between;">
                            <span style="color: #ff3344; font-size: 0.8rem; font-weight: 700;">SELL PUT (PE)</span>
                            <span style="color: #ff5252; font-size: 0.85rem; font-weight: 700;">₹{next_rec['pe_ltp']:.2f} LTP</span>
                        </div>
                        <div class="strike-leg-val">{next_rec['sell_pe']} PE</div>
                        <div style="font-size: 0.78rem; color: #64748b; margin-top: 2px;">
                            -{next_rec['pe_otm_pts']} pts (-{next_rec['pe_otm_pct']}%) OTM | IV: {next_rec['pe_iv']:.1f}%
                        </div>
                        <div style="font-size: 0.74rem; color: #475569; margin-top: 2px;">
                            OI: <b>{next_rec['pe_oi']:,}</b>
                        </div>
                        <div style="font-size: 0.75rem; color: #2563eb; margin-top: 4px;">
                            🛡️ Buy <b>{next_rec['hedge_pe']} PE</b> {hedge_pe_note_next}
                        </div>
                    </div>
                </div>
                <div class="breakeven-corridor">
                    <div style="font-size: 0.78rem; color: #64748b; display: flex; justify-content: space-between;">
                        <span>LIVE PREMIUM: <b style="color: #059669;">₹{next_rec['total_premium']:.2f}</b></span>
                        <span>Safe Corridor: <b>{next_rec['safe_range_pts']} pts</b></span>
                        <span>DTE: <b>{next_rec['dte']} Days</b></span>
                    </div>
                    <div style="font-size: 1.05rem; font-weight: 700; color: #0f172a; margin: 4px 0;">
                        {next_rec['lower_breakeven']} &nbsp;⟵ &nbsp;<span style="color: #16a34a;">{next_rec['safe_range_pts']} pts Safe Zone</span> &nbsp;⟶ &nbsp;{next_rec['upper_breakeven']}
                    </div>
                </div>
                <div style="font-size: 0.76rem; color: #64748b; margin-top: 8px;">
                    <b>Adjustment Trigger:</b> {next_rec['stop_loss_guideline']}
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # Live NSE Option Chain Table Expander
    with st.expander("📊 View Live NSE Option Chain Table (Direct from nseindia.com/option-chain)", expanded=False):
        st.markdown(
            f"""
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                <span style="color: #64748b; font-size: 0.88rem;">Official live strike chain from NSE India for current expiry <b>{curr_rec['expiry_date']}</b> (Underlying: ₹{advisor.get('atm_strike', 24600):,})</span>
                <a href="https://www.nseindia.com/option-chain" target="_blank" style="background: rgba(25, 118, 210, 0.15); color: #2563eb; border: 1px solid #1976d2; padding: 4px 12px; border-radius: 4px; text-decoration: none; font-size: 0.82rem; font-weight: 600;">
                    ↗ Open nseindia.com/option-chain
                </a>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if curr_chain and "strikes_map" in curr_chain:
            atm = advisor["atm_strike"]
            strikes_to_show = [s for s in sorted(curr_chain["strikes_map"].keys()) if abs(s - atm) <= 600]
            oc_records = []
            for s in strikes_to_show:
                d = curr_chain["strikes_map"].get(s, {})
                is_atm = "🎯 " if s == atm else ""
                oc_records.append({
                    "CE OI": d.get("ce_oi", 0),
                    "CE Change": d.get("ce_change", 0.0),
                    "CE LTP": d.get("ce_ltp", 0.0),
                    "Strike": f"{is_atm}{s}",
                    "PE LTP": d.get("pe_ltp", 0.0),
                    "PE Change": d.get("pe_change", 0.0),
                    "PE OI": d.get("pe_oi", 0),
                })
            oc_df = pd.DataFrame(oc_records)
            st.dataframe(
                oc_df.style.format({
                    "CE OI": "{:,}",
                    "CE Change": "{:+.2f}",
                    "CE LTP": "₹{:.2f}",
                    "PE LTP": "₹{:.2f}",
                    "PE Change": "{:+.2f}",
                    "PE OI": "{:,}",
                }),
                hide_index=True,
                use_container_width=True,
            )

    st.markdown("---")

    # --- SECTION: 1% WEEKLY NIFTY INDEX OPTION SYSTEM ---
    weekly_sys = WeeklyNiftySystem()
    st.subheader("🎯 1% Weekly NIFTY Index Option System (Consistent Defined-Risk Engine)")
    st.caption(
        "Systematic NIFTY-only weekly Iron Condor builder: enforces VIX & trend regime gating, 30% cash reserve for margin spikes, "
        "defined-risk wings, 65% profit-booking target, and mechanical adjustment triggers."
    )

    wc1, wc2, wc3, wc4, wc5 = st.columns([1.2, 0.9, 0.9, 0.9, 0.9])
    with wc1:
        sys_cap = st.number_input("Total Capital (₹)", min_value=100000, max_value=50000000, value=500000, step=50000, key="ws_cap")
    with wc2:
        sys_target = st.number_input("Weekly Target %", min_value=0.3, max_value=5.0, value=1.0, step=0.1, key="ws_tgt")
    with wc3:
        sys_sl = st.number_input("Hard Max Loss %", min_value=-5.0, max_value=-0.5, value=-1.5, step=0.25, key="ws_sl")
    with wc4:
        sys_res = st.number_input("Cash Reserve %", min_value=10, max_value=60, value=30, step=5, key="ws_res")
    with wc5:
        sys_wing = st.selectbox("Wing Width (pts)", [200, 250, 300], index=0, key="ws_wing")

    w_plan = weekly_sys.build_weekly_plan(
        capital=float(sys_cap),
        target_pct=float(sys_target),
        max_loss_pct=float(sys_sl),
        reserve_pct=float(sys_res),
        wing_width=int(sys_wing),
        spot=ltp,
        curr_chain=curr_chain,
        advisor=advisor,
        tech_data=tech_data,
        macro_data=macro_data,
    )

    # Regime Banner + KPI Strip
    st.markdown(
        f"""
        <div class="strike-card" style="border-left: 4px solid {w_plan['regime_color']}; padding: 12px 16px; margin-bottom: 10px;">
            <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 4px;">
                <span style="font-size: 0.96rem; font-weight: 800; color: {w_plan['regime_color']};">🚦 Regime Gate: {w_plan['regime_level']} • {w_plan['structure_mode']}</span>
                <span style="font-size: 0.8rem; color: #334155;">Expiry: <b>{w_plan['expiry']}</b> ({w_plan['dte']} DTE) • Recommended Size: <b>{w_plan['recommended_lots']} Lot(s) ({w_plan['total_qty']} Qty)</b></span>
            </div>
            <div style="font-size: 0.82rem; color: #64748b;">{' '.join(w_plan['regime_notes'])}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    wk1, wk2, wk3, wk4 = st.columns(4)
    with wk1:
        st.markdown(
            f"<div class='metric-container' style='border-top:3px solid #059669;padding:12px 14px;'>"
            f"<div class='metric-label'>Net Credit & Max Profit</div>"
            f"<div class='metric-val' style='font-size:1.35rem;color:#059669;'>{w_plan['net_credit_pts']:.2f} pts (₹{w_plan['max_profit_rs']:,.0f})</div>"
            f"<div style='font-size:0.74rem;color:#64748b;'>Max ROI on Capital: {w_plan['est_max_roi_on_capital']:.2f}%</div></div>",
            unsafe_allow_html=True,
        )
    with wk2:
        st.markdown(
            f"<div class='metric-container' style='border-top:3px solid #2563eb;padding:12px 14px;'>"
            f"<div class='metric-label'>65% Profit-Book Target</div>"
            f"<div class='metric-val' style='font-size:1.35rem;color:#2563eb;'>₹{w_plan['profit_book_target_rs']:,.0f} ({w_plan['est_roi_on_capital']:.2f}%)</div>"
            f"<div style='font-size:0.74rem;color:#64748b;'>Goal ({sys_target:.1f}%): ₹{w_plan['target_weekly_rs']:,.0f}</div></div>",
            unsafe_allow_html=True,
        )
    with wk3:
        st.markdown(
            f"<div class='metric-container' style='border-top:3px solid #ff5252;padding:12px 14px;'>"
            f"<div class='metric-label'>Hard Weekly SL / Wing Cap</div>"
            f"<div class='metric-val' style='font-size:1.35rem;color:#ff5252;'>₹{w_plan['hard_sl_rs']:,.0f}</div>"
            f"<div style='font-size:0.74rem;color:#64748b;'>Wing Capped Max Risk: -₹{w_plan['capped_max_loss_rs']:,.0f}</div></div>",
            unsafe_allow_html=True,
        )
    with wk4:
        st.markdown(
            f"<div class='metric-container' style='border-top:3px solid #d97706;padding:12px 14px;'>"
            f"<div class='metric-label'>Safe Zone & Margin</div>"
            f"<div class='metric-val' style='font-size:1.1rem;color:#0f172a;'>{w_plan['lower_be']:,.0f} ↔ {w_plan['upper_be']:,.0f}</div>"
            f"<div style='font-size:0.74rem;color:#64748b;'>Deployed: ₹{w_plan['deployed_margin']:,.0f} • Reserve: ₹{w_plan['reserve_cash']:,.0f}</div></div>",
            unsafe_allow_html=True,
        )

    st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)

    # 4-Leg Blueprint + 1-Click Load Button
    leg_cols = st.columns(4)
    for idx, wleg in enumerate(w_plan["legs"]):
        s_col = "#ff5252" if wleg["side"] == "SELL" else "#2563eb"
        with leg_cols[idx]:
            st.markdown(
                f"<div class='strike-card' style='padding:10px 12px;border-left:3px solid {s_col};'>"
                f"<div style='font-size:0.74rem;font-weight:800;color:{s_col};'>{wleg['side']} {wleg['lots']} LOT(S)</div>"
                f"<div style='font-size:1.05rem;font-weight:800;color:#0f172a;'>{wleg['strike']} {wleg['type']}</div>"
                f"<div style='font-size:0.8rem;color:#334155;'>Live LTP: <b>₹{wleg['entry_price']:.2f}</b></div>"
                f"</div>",
                unsafe_allow_html=True,
            )

    st.caption(
        f"⚙️ **Mechanical Adjustment Rules:** Exit/roll Call if {w_plan['legs'][0]['strike']} CE hits ₹{w_plan['ce_sl_trigger']} (1.75x) or Spot crosses {w_plan['legs'][0]['strike']}; "
        f"exit/roll Put if {w_plan['legs'][2]['strike']} PE hits ₹{w_plan['pe_sl_trigger']} (1.75x) or Spot crosses {w_plan['legs'][2]['strike']}. "
        "Always roll the untested side closer before adding risk."
    )

    auth_sess = st.session_state.get("auth_session")
    auth_uid = auth_sess.get("user_id") if auth_sess else None
    auth_tok = auth_sess.get("access_token") if auth_sess else None
    if "active_positions" not in st.session_state:
        st.session_state["active_positions"] = pos_manager.load_positions(
            user_id=auth_uid, access_token=auth_tok
        )

    if st.button("🚀 Load This 4-Leg Iron Condor into My Active Positions", key="btn_load_weekly_ic", use_container_width=True):
        st.session_state["active_positions"] = pos_manager.clear_positions(
            user_id=auth_uid, access_token=auth_tok
        )
        for wl in w_plan["legs"]:
            st.session_state["active_positions"] = pos_manager.add_position(
                st.session_state["active_positions"],
                side=wl["side"],
                opt_type=wl["type"],
                strike=wl["strike"],
                expiry=wl["expiry"],
                lots=wl["lots"],
                entry_price=wl["entry_price"],
                exit_price=0.0,
                user_id=auth_uid,
                access_token=auth_tok,
            )
        st.success("Loaded 4-Leg NIFTY Iron Condor into My Active Positions below!")
        st.rerun()

    st.markdown("---")

with ws_tab2:
    # --- SECTION: MY ACTIVE POSITIONS & RISK/PROFIT STRATEGY ADVISOR ---

    st.subheader("💼 My Active Positions & Risk / Profit Adjustment Advisor")
    sync_label = (
        f"☁️ Synced to `{auth_sess['email']}`"
        if auth_sess
        else "💻 Guest Mode (Sign in from sidebar to save positions per-user in the cloud)"
    )
    st.caption(
        f"Enter your open or closed NIFTY option legs below ({sync_label}). "
        "Positions are marked to market against the live NSE Option Chain to calculate real-time P&L, payoff, and tailored strategies."
    )

    avail_expiries = official_expiries[:4] if official_expiries else [curr_chain.get("expiry", "17-Nov-2026")]
    atm_default = int(round(ltp / 50.0) * 50) if ltp > 0 else 25200
    strike_choices = list(range(atm_default - 1200, atm_default + 1250, 50))
    default_ce_idx = strike_choices.index(atm_default + 200) if (atm_default + 200) in strike_choices else len(strike_choices) // 2

    # Auto-sync Zerodha positions when connected & auto-sync enabled (or right after 1-click redirect)
    _kite_k, _kite_s, _kite_t = get_kite_credentials(
        st.session_state.get("kite_api_key", ""),
        st.session_state.get("kite_api_secret", ""),
        st.session_state.get("kite_access_token", ""),
    )
    _should_auto_sync = bool(
        _kite_k
        and _kite_t
        and (
            st.session_state.pop("kite_just_connected", False)
            or (
                st.session_state.get("kite_auto_sync", True)
                and (time.time() - st.session_state.get("kite_last_sync_ts", 0.0) >= 30.0)
            )
        )
    )
    if _should_auto_sync:
        ok_auto, msg_auto, auto_legs = fetch_kite_positions(
            _kite_k, _kite_t, official_expiries=official_expiries
        )
        st.session_state["kite_last_sync_ts"] = time.time()
        if ok_auto:
            st.session_state["kite_sync_error"] = ""
            st.session_state["kite_sync_status"] = f"🟢 {msg_auto} (Synced {time.strftime('%H:%M:%S')})"
            st.session_state["active_positions"] = pos_manager.clear_positions(
                user_id=auth_uid, access_token=auth_tok
            )
            for zl in auto_legs:
                st.session_state["active_positions"] = pos_manager.add_position(
                    st.session_state["active_positions"],
                    side=zl["side"],
                    opt_type=zl["type"],
                    strike=zl["strike"],
                    expiry=zl["expiry"],
                    lots=zl["lots"],
                    entry_price=zl["entry_price"],
                    exit_price=zl["exit_price"],
                    user_id=auth_uid,
                    access_token=auth_tok,
                )
        else:
            st.session_state["kite_sync_error"] = msg_auto
            if "token" in msg_auto.lower() or "expired" in msg_auto.lower() or "invalid" in msg_auto.lower():
                st.session_state["kite_access_token"] = ""
                _save_kite_cookie()

    with st.expander(
        "🔗 Sync Positions from Zerodha Kite (1-Click Auto-Sync or CSV)",
        expanded=bool(st.session_state.get("kite_sync_error")),
    ):
        if st.session_state.get("kite_sync_status"):
            st.success(st.session_state["kite_sync_status"])
        if st.session_state.get("kite_sync_error"):
            st.error(st.session_state["kite_sync_error"])

        z_tab1, z_tab2 = st.tabs(["⚡ 1-Click Kite Auto-Sync", "📄 Kite Web CSV Upload"])
        with z_tab1:
            st.caption(
                "Set your Kite app Redirect URL once in `developers.kite.trade` to your dashboard URL "
                "(`https://nifty-50-option.streamlit.app/` or `http://localhost:8501/`). "
                "After that, click **1-Click Login with Zerodha** each morning and positions sync automatically."
            )
            zc1, zc2, zc3 = st.columns([1.1, 1.1, 1.2])
            with zc1:
                z_api_key = st.text_input(
                    "Zerodha API Key",
                    value=st.session_state.get("kite_api_key", ""),
                    type="password",
                    key="z_api_key_in",
                )
            with zc2:
                z_api_secret = st.text_input(
                    "Zerodha API Secret (for auto-login)",
                    value=st.session_state.get("kite_api_secret", ""),
                    type="password",
                    key="z_api_secret_in",
                )
            with zc3:
                z_access_token = st.text_input(
                    "Daily Access Token (auto-filled on login)",
                    value=st.session_state.get("kite_access_token", ""),
                    type="password",
                    key="z_access_tok_in",
                )

            zb1, zb2, zb3, zb4 = st.columns([1.2, 1.1, 1.1, 1.0])
            with zb1:
                eff_key = z_api_key.strip() or _kite_k
                if eff_key:
                    st.link_button(
                        "🔗 1-Click Login with Zerodha ↗",
                        f"https://kite.zerodha.com/connect/login?v=3&api_key={eff_key}",
                        use_container_width=True,
                    )
                else:
                    st.info("Enter API Key & Secret first")
            with zb2:
                if st.button("💾 Save Key & Secret", key="btn_save_kite_cfg", use_container_width=True):
                    st.session_state["kite_api_key"] = z_api_key.strip()
                    st.session_state["kite_api_secret"] = z_api_secret.strip()
                    st.session_state["kite_access_token"] = z_access_token.strip()
                    _save_kite_cookie()
                    st.success("Saved! Click 1-Click Login with Zerodha.")
                    st.rerun()
            with zb3:
                if st.button("🔄 Sync Now", key="btn_sync_zerodha", use_container_width=True):
                    st.session_state["kite_api_key"] = z_api_key.strip()
                    st.session_state["kite_api_secret"] = z_api_secret.strip()
                    st.session_state["kite_access_token"] = z_access_token.strip()
                    _save_kite_cookie()
                    ok_z, msg_z, z_legs = fetch_kite_positions(
                        z_api_key, z_access_token, official_expiries=official_expiries
                    )
                    if ok_z:
                        st.session_state["kite_sync_error"] = ""
                        st.session_state["kite_sync_status"] = f"🟢 {msg_z} (Synced {time.strftime('%H:%M:%S')})"
                        st.session_state["kite_last_sync_ts"] = time.time()
                        st.session_state["active_positions"] = pos_manager.clear_positions(
                            user_id=auth_uid, access_token=auth_tok
                        )
                        for zl in z_legs:
                            st.session_state["active_positions"] = pos_manager.add_position(
                                st.session_state["active_positions"],
                                side=zl["side"],
                                opt_type=zl["type"],
                                strike=zl["strike"],
                                expiry=zl["expiry"],
                                lots=zl["lots"],
                                entry_price=zl["entry_price"],
                                exit_price=zl["exit_price"],
                                user_id=auth_uid,
                                access_token=auth_tok,
                            )
                        st.rerun()
                    else:
                        st.session_state["kite_sync_error"] = msg_z
                        st.rerun()
            with zb4:
                auto_chk = st.checkbox(
                    "⚡ Auto-Sync",
                    value=st.session_state.get("kite_auto_sync", True),
                    key="z_auto_sync_chk",
                    help="Automatically syncs Zerodha positions on every 30s refresh while connected.",
                )
                if auto_chk != st.session_state.get("kite_auto_sync", True):
                    st.session_state["kite_auto_sync"] = auto_chk
                    _save_kite_cookie()

        with z_tab2:
            st.caption("No Kite Connect API? Export your positions CSV from `kite.zerodha.com/positions` and upload it below.")
            z_csv_file = st.file_uploader("Upload Kite Positions CSV", type=["csv"], key="z_csv_up")
            z_csv_replace = st.checkbox("Replace current positions on CSV import", value=True, key="z_csv_replace")
            if z_csv_file is not None:
                if st.button("📥 Import Kite CSV", key="btn_import_kite_csv"):
                    csv_text = z_csv_file.getvalue().decode("utf-8", errors="ignore")
                    ok_c, msg_c, c_legs = parse_kite_csv(csv_text, official_expiries=official_expiries)
                    if ok_c and c_legs:
                        if z_csv_replace:
                            st.session_state["active_positions"] = pos_manager.clear_positions(
                                user_id=auth_uid, access_token=auth_tok
                            )
                        for cl in c_legs:
                            st.session_state["active_positions"] = pos_manager.add_position(
                                st.session_state["active_positions"],
                                side=cl["side"],
                                opt_type=cl["type"],
                                strike=cl["strike"],
                                expiry=cl["expiry"],
                                lots=cl["lots"],
                                entry_price=cl["entry_price"],
                                exit_price=cl["exit_price"],
                                user_id=auth_uid,
                                access_token=auth_tok,
                            )
                        st.success(msg_c)
                        st.rerun()
                    else:
                        st.error(msg_c)

    with st.form("add_position_form", clear_on_submit=False):
        f_c1, f_c2, f_c3, f_c4, f_c5, f_c6, f_c7, f_c8 = st.columns([0.9, 0.8, 1.3, 1.0, 0.9, 1.15, 1.15, 1.1])
        with f_c1:
            pos_side = st.selectbox("Side", ["SELL", "BUY"], key="pos_side")
        with f_c2:
            pos_type = st.selectbox("Type", ["CE", "PE"], key="pos_type")
        with f_c3:
            pos_expiry = st.selectbox("Expiry", avail_expiries, key="pos_expiry")
        with f_c4:
            pos_strike = st.selectbox("Strike", strike_choices, index=default_ce_idx, key="pos_strike")
        with f_c5:
            pos_lots = st.number_input("Lots (65/lot)", min_value=1, max_value=500, value=1, step=1, key="pos_lots")
        with f_c6:
            pos_entry = st.number_input(
                "Entry ₹ (0=Live)", min_value=0.0, max_value=5000.0, value=0.0, step=0.5, key="pos_entry"
            )
        with f_c7:
            pos_exit = st.number_input(
                "Exit ₹ (0=Open)", min_value=0.0, max_value=5000.0, value=0.0, step=0.5, key="pos_exit"
            )
        with f_c8:
            st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
            submitted_pos = st.form_submit_button("➕ Add Position", use_container_width=True)

        if submitted_pos:
            resolved_entry = float(pos_entry)
            if resolved_entry <= 0.0:
                target_chain = next_chain if (next_chain and pos_expiry == next_chain.get("expiry")) else curr_chain
                s_row = (target_chain or {}).get("strikes_map", {}).get(int(pos_strike), {})
                resolved_entry = float(s_row.get("ce_ltp" if pos_type == "CE" else "pe_ltp", 0.0))
                if resolved_entry <= 0.0:
                    resolved_entry = 50.0
            st.session_state["active_positions"] = pos_manager.add_position(
                st.session_state["active_positions"],
                side=pos_side,
                opt_type=pos_type,
                strike=int(pos_strike),
                expiry=pos_expiry,
                lots=int(pos_lots),
                entry_price=resolved_entry,
                exit_price=float(pos_exit),
                user_id=auth_uid,
                access_token=auth_tok,
            )
            st.rerun()

    active_pos_list = st.session_state["active_positions"]

    if active_pos_list:
        eval_res = pos_manager.evaluate_portfolio(
            positions=active_pos_list,
            spot=ltp,
            curr_chain=curr_chain,
            next_chain=next_chain,
            tech_data=tech_data,
            dte_curr=advisor.get("curr", {}).get("dte", 4),
        )

        # Portfolio KPI Strip
        pk1, pk2, pk3, pk4 = st.columns(4)
        mtm_val = eval_res["total_pnl"]
        realized_val = eval_res.get("realized_pnl", 0.0)
        open_val = eval_res.get("open_mtm_pnl", 0.0)
        mtm_color = "#059669" if mtm_val >= 0 else "#ff5252"
        mtm_sign = "+" if mtm_val >= 0 else ""

        with pk1:
            st.markdown(
                f"""
                <div class="metric-container" style="border-top: 3px solid {mtm_color}; padding: 12px 14px;">
                    <div class="metric-label">Today's Total P&L</div>
                    <div class="metric-val" style="font-size: 1.45rem; color: {mtm_color};">{mtm_sign}₹{mtm_val:,.0f}</div>
                    <div style="font-size: 0.72rem; color: #64748b;">Realized: ₹{realized_val:,.0f} • Open MTM: ₹{open_val:,.0f}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with pk2:
            st.markdown(
                f"""
                <div class="metric-container" style="border-top: 3px solid #2563eb; padding: 12px 14px;">
                    <div class="metric-label">Detected Strategy</div>
                    <div class="metric-val" style="font-size: 1.05rem; color: #0f172a;">{eval_res['structure']}</div>
                    <div style="font-size: 0.74rem; color: #64748b;">Breakevens: {', '.join(str(b) for b in eval_res['breakevens']) if eval_res['breakevens'] else 'N/A'}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with pk3:
            nd = eval_res["net_delta"]
            nd_color = "#16a34a" if abs(nd) < 0.25 else ("#2563eb" if nd > 0 else "#ff9800")
            nd_bias = "Delta-Neutral" if abs(nd) < 0.25 else ("Net Bullish" if nd > 0 else "Net Bearish")
            st.markdown(
                f"""
                <div class="metric-container" style="border-top: 3px solid {nd_color}; padding: 12px 14px;">
                    <div class="metric-label">Net Portfolio Delta</div>
                    <div class="metric-val" style="font-size: 1.45rem; color: {nd_color};">{nd:+.2f}</div>
                    <div style="font-size: 0.74rem; color: #64748b;">{nd_bias}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with pk4:
            rp_color = "#16a34a" if eval_res["is_hedged"] else "#ff5252"
            max_p = eval_res.get("max_profit", 0.0)
            st.markdown(
                f"""
                <div class="metric-container" style="border-top: 3px solid {rp_color}; padding: 12px 14px;">
                    <div class="metric-label">Risk Profile</div>
                    <div class="metric-val" style="font-size: 1.0rem; color: {rp_color};">{eval_res['risk_profile']}</div>
                    <div style="font-size: 0.74rem; color: #64748b;">Max Expiry Profit: ₹{max_p:,.0f}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)

        # Active Legs Table + Remove Controls
        hdr_col1, hdr_col2 = st.columns([5, 1])
        with hdr_col1:
            st.markdown("**📋 Open Option Legs (Live NSE Mark-to-Market)**")
        with hdr_col2:
            if st.button("🗑️ Clear All", key="clear_all_positions", use_container_width=True):
                st.session_state["active_positions"] = pos_manager.clear_positions(
                    user_id=auth_uid, access_token=auth_tok
                )
                st.rerun()

        if "editing_leg_id" not in st.session_state:
            st.session_state["editing_leg_id"] = None

        for leg in eval_res["enriched_legs"]:
            l_col1, l_col2, l_col3 = st.columns([10.5, 0.75, 0.75])
            side_color = "#ff5252" if leg["side"] == "SELL" else "#2563eb"
            pnl_color = "#059669" if leg["pnl"] >= 0 else "#ff5252"
            pnl_sign = "+" if leg["pnl"] >= 0 else ""
            with l_col1:
                price_trail = (
                    f"Entry: <b>₹{leg['entry_price']:.2f}</b> → Exit: <b>₹{leg['exit_price']:.2f}</b>"
                    if leg.get("is_closed")
                    else f"Entry: <b>₹{leg['entry_price']:.2f}</b> → Live: <b>₹{leg['live_ltp']:.2f}</b>"
                )
                st.markdown(
                    f"""
                    <div class="strike-card" style="padding: 10px 14px; margin-bottom: 6px; border-left: 4px solid {side_color};">
                        <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
                            <div>
                                <span style="font-weight: 800; color: {side_color}; font-size: 0.86rem;">{leg['side']}</span>
                                <span style="font-weight: 800; color: #0f172a; font-size: 0.96rem; margin-left: 6px;">NIFTY {leg['strike']} {leg['type']}</span>
                                <span style="font-size: 0.78rem; color: #64748b; margin-left: 8px;">{leg['expiry']} • {leg['lots']} lot(s) ({leg['qty']} qty)</span>
                            </div>
                            <div style="display: flex; align-items: center; gap: 14px; flex-wrap: wrap;">
                                <span style="font-size: 0.82rem; color: #334155;">{price_trail}</span>
                                <span style="font-size: 0.82rem; color: #64748b;">Dist: <b>{leg['dist_pts']:+.0f} pts</b> ({leg['dist_pct']:+.2f}%)</span>
                                <span style="font-size: 0.9rem; font-weight: 800; color: {pnl_color};">{pnl_sign}₹{leg['pnl']:,.0f} ({leg['pts_pnl']:+.2f} pts)</span>
                                <span style="font-size: 0.72rem; font-weight: 700; color: {leg['status_color']}; background: #f1f5f9; padding: 2px 8px; border-radius: 4px;">{leg['status']}</span>
                            </div>
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            with l_col2:
                if st.button("✏️", key=f"edit_leg_btn_{leg['id']}", help="Edit leg"):
                    st.session_state["editing_leg_id"] = (
                        None if st.session_state["editing_leg_id"] == leg["id"] else leg["id"]
                    )
                    st.rerun()
            with l_col3:
                if st.button("✖", key=f"del_leg_{leg['id']}", help="Remove leg"):
                    if st.session_state["editing_leg_id"] == leg["id"]:
                        st.session_state["editing_leg_id"] = None
                    st.session_state["active_positions"] = pos_manager.remove_position(
                        st.session_state["active_positions"],
                        leg["id"],
                        user_id=auth_uid,
                        access_token=auth_tok,
                    )
                    st.rerun()

            if st.session_state.get("editing_leg_id") == leg["id"]:
                edit_expiries = list(dict.fromkeys(avail_expiries + [leg["expiry"]]))
                edit_strikes = sorted(set(strike_choices + [int(leg["strike"])]))
                with st.form(f"edit_leg_form_{leg['id']}"):
                    ec1, ec2, ec3, ec4, ec5, ec6, ec7, ec8, ec9 = st.columns([0.85, 0.75, 1.2, 0.95, 0.75, 1.0, 1.0, 0.8, 0.8])
                    with ec1:
                        e_side = st.selectbox("Side", ["SELL", "BUY"], index=0 if leg["side"] == "SELL" else 1, key=f"e_side_{leg['id']}")
                    with ec2:
                        e_type = st.selectbox("Type", ["CE", "PE"], index=0 if leg["type"] == "CE" else 1, key=f"e_type_{leg['id']}")
                    with ec3:
                        e_exp = st.selectbox("Expiry", edit_expiries, index=edit_expiries.index(leg["expiry"]), key=f"e_exp_{leg['id']}")
                    with ec4:
                        e_strike = st.selectbox("Strike", edit_strikes, index=edit_strikes.index(int(leg["strike"])), key=f"e_strike_{leg['id']}")
                    with ec5:
                        e_lots = st.number_input("Lots", min_value=1, max_value=500, value=int(leg["lots"]), step=1, key=f"e_lots_{leg['id']}")
                    with ec6:
                        e_entry = st.number_input("Entry ₹", min_value=0.0, max_value=5000.0, value=float(leg["entry_price"]), step=0.5, key=f"e_entry_{leg['id']}")
                    with ec7:
                        e_exit = st.number_input("Exit ₹ (0=Open)", min_value=0.0, max_value=5000.0, value=float(leg.get("exit_price", 0.0)), step=0.5, key=f"e_exit_{leg['id']}")
                    with ec8:
                        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                        save_edit = st.form_submit_button("💾 Save", use_container_width=True)
                    with ec9:
                        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                        cancel_edit = st.form_submit_button("Cancel", use_container_width=True)

                    if save_edit:
                        resolved_e = float(e_entry)
                        if resolved_e <= 0.0:
                            t_chain = next_chain if (next_chain and e_exp == next_chain.get("expiry")) else curr_chain
                            s_r = (t_chain or {}).get("strikes_map", {}).get(int(e_strike), {})
                            resolved_e = float(s_r.get("ce_ltp" if e_type == "CE" else "pe_ltp", 0.0)) or 50.0
                        st.session_state["active_positions"] = pos_manager.update_position(
                            st.session_state["active_positions"],
                            leg_id=leg["id"],
                            side=e_side,
                            opt_type=e_type,
                            strike=int(e_strike),
                            expiry=e_exp,
                            lots=int(e_lots),
                            entry_price=resolved_e,
                            exit_price=float(e_exit),
                            user_id=auth_uid,
                            access_token=auth_tok,
                        )
                        st.session_state["editing_leg_id"] = None
                        st.rerun()
                    elif cancel_edit:
                        st.session_state["editing_leg_id"] = None
                        st.rerun()

        # Strategy Suggestions + Expiry Payoff Curve
        strat_col, payoff_col = st.columns([1.25, 1.0])
        with strat_col:
            st.markdown("**🛡️ Suggested Strategy to Minimize Risk & Increase Profit**")
            for sug in eval_res["suggestions"]:
                st.markdown(
                    f"""
                    <div class="strike-card" style="padding: 12px 15px; margin-bottom: 8px; border-left: 4px solid {sug['color']};">
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
                            <span style="font-size: 0.72rem; font-weight: 700; color: {sug['color']};">{sug['category']} • {sug['priority']}</span>
                        </div>
                        <div style="font-size: 0.92rem; font-weight: 700; color: #0f172a; margin-bottom: 4px;">{sug['title']}</div>
                        <div style="font-size: 0.83rem; color: #334155; line-height: 1.45; margin-bottom: 4px;">{sug['action']}</div>
                        <div style="font-size: 0.76rem; color: #64748b;"><i>Why: {sug['why']}</i></div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

        with payoff_col:
            st.markdown("**📈 Expiry Payoff Curve**")
            pc = eval_res.get("payoff_curve")
            if pc and pc["spots"]:
                fig_payoff = go.Figure()
                fig_payoff.add_trace(
                    go.Scatter(
                        x=pc["spots"],
                        y=pc["pnls"],
                        mode="lines",
                        name="Expiry P&L",
                        line=dict(color="#2563eb", width=2.5),
                        fill="tozeroy",
                        fillcolor="rgba(100, 181, 246, 0.12)",
                    )
                )
                fig_payoff.add_hline(y=0, line_dash="dash", line_color="#64748b", line_width=1)
                if ltp > 0:
                    fig_payoff.add_vline(
                        x=ltp,
                        line_dash="dot",
                        line_color="#d97706",
                        annotation_text=f"Spot {ltp:,.0f}",
                        annotation_position="top right",
                    )
                fig_payoff.update_layout(
                    template="plotly_white",
                    height=320,
                    margin=dict(l=10, r=10, t=25, b=10),
                    paper_bgcolor="rgba(0,0,0,0)",
                    plot_bgcolor="#f8fafc",
                    xaxis_title="NIFTY Expiry Spot",
                    yaxis_title="P&L (₹)",
                    showlegend=False,
                )
                st.plotly_chart(fig_payoff, use_container_width=True)
    else:
        eval_res = None
        st.info(
            "No active positions entered yet. Use the form above to add your open NIFTY option legs "
            "(e.g., SELL 25450 CE / SELL 24850 PE) to see live MTM P&L, expiry payoff, and tailored risk/profit adjustments."
        )

    # --- SUBSECTION: AI POSITION STRATEGIST (GROQ / XAI GROK / GEMINI) ---
    if "gemini_chat" not in st.session_state:
        st.session_state["gemini_chat"] = []
    if "saved_ai_keys" not in st.session_state:
        st.session_state["saved_ai_keys"] = {}
    if "gemini_expanded" not in st.session_state:
        st.session_state["gemini_expanded"] = False

    with st.expander(
        "🤖 AI Position Strategist — Groq / xAI Grok / Gemini (Live Analysis)",
        expanded=bool(st.session_state["gemini_expanded"] or st.session_state["gemini_chat"]),
    ):
        st.caption(
            "Automatically reads your live positions, NSE option chain, technicals (RSI/ADX/SuperTrend/VWAP), "
            "and Google Finance macro cues. Switch providers anytime if one is busy."
        )
        GOOGLE_AI_MODE_LABEL = "🌐 Google AI Mode (No API Key)"
        provider_names = list(AI_PROVIDERS.keys()) + [GOOGLE_AI_MODE_LABEL]
        ai_col1, ai_col2, ai_col3 = st.columns([1.5, 1.8, 1.0])
        with ai_col1:
            selected_ai = st.selectbox("AI Provider", provider_names, key="ai_provider_select")

        is_google_ai_mode = selected_ai == GOOGLE_AI_MODE_LABEL
        if is_google_ai_mode:
            cfg_ai = {}
            secret_ai_key = ""
            resolved_ai_key = "NO_KEY_NEEDED"
            with ai_col2:
                st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                st.info("No API Key required — generates a pre-filled Google AI Mode link.")
            with ai_col3:
                st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                st.markdown("[Google AI Mode ↗](https://www.google.com/search?udm=50)")
        else:
            cfg_ai = AI_PROVIDERS[selected_ai]
            secret_ai_key = get_provider_api_key(selected_ai, "")
            saved_session_key = st.session_state["saved_ai_keys"].get(selected_ai, "")

            with ai_col2:
                if not secret_ai_key:
                    ai_key_in = st.text_input(
                        f"{selected_ai.split('(')[0].strip()} API Key",
                        value=saved_session_key,
                        type="password",
                        key=f"ai_key_widget_{cfg_ai['secret_name']}",
                        placeholder=cfg_ai["placeholder"],
                    )
                    if ai_key_in and ai_key_in.strip():
                        st.session_state["saved_ai_keys"][selected_ai] = ai_key_in.strip()
                        st.session_state["gemini_expanded"] = True
                else:
                    st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                    st.success("✅ Configured in Secrets")

            with ai_col3:
                st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                resolved_ai_key = secret_ai_key or st.session_state["saved_ai_keys"].get(selected_ai, "")
                if resolved_ai_key and not secret_ai_key:
                    st.success("✅ Key ready")
                elif not secret_ai_key:
                    st.markdown(f"[Get API Key ↗]({cfg_ai['signup_url']})")

        qb1, qb2, qb3, qb4 = st.columns([1.2, 1.3, 1.2, 0.7])
        quick_prompt = None
        with qb1:
            if st.button("🛡️ Analyze Risk & Hedges", key="gm_risk", use_container_width=True):
                st.session_state["gemini_expanded"] = True
                quick_prompt = "Analyze my current positions' tail risk, net delta, and suggest exact strike hedges with live prices."
        with qb2:
            if st.button("⚡ What if NIFTY ±200 pts?", key="gm_move", use_container_width=True):
                st.session_state["gemini_expanded"] = True
                quick_prompt = "Stress-test my current positions if NIFTY moves +200 pts or -200 pts today, and give exact adjustment steps."
        with qb3:
            if st.button("💰 Profit-Book / Roll Plan", key="gm_roll", use_container_width=True):
                st.session_state["gemini_expanded"] = True
                quick_prompt = "Based on current technicals, VIX, and macro cues, should I hold, book profits, or roll any legs?"
        with qb4:
            if st.button("🧹 Clear", key="gm_clear", use_container_width=True):
                st.session_state["gemini_chat"] = []
                st.session_state["gemini_expanded"] = True
                st.rerun()

        with st.form("gemini_chat_form", clear_on_submit=True):
            gc1, gc2 = st.columns([5, 1])
            with gc1:
                custom_q = st.text_input(
                    "Ask AI about your positions or market setup",
                    placeholder="e.g., Should I add a 24800 PE hedge or convert to an Iron Condor?",
                    label_visibility="collapsed",
                )
            with gc2:
                send_q = st.form_submit_button("Ask AI ✨", use_container_width=True)

        active_prompt = quick_prompt or (custom_q.strip() if send_q and custom_q.strip() else None)
        if active_prompt:
            st.session_state["gemini_expanded"] = True
            ctx = build_market_context(
                spot=ltp,
                advisor=advisor,
                eval_res=eval_res,
                tech_data=tech_data,
                macro_data=macro_data,
            )
            if is_google_ai_mode:
                full_prompt = (
                    f"Analyze my NIFTY 50 option positions and suggest risk-minimization / profit adjustments.\n\n"
                    f"Question: {active_prompt}\n\n{ctx}"
                )
                google_ai_url = f"https://www.google.com/search?udm=50&q={urllib.parse.quote(full_prompt[:1800])}"
                gl1, gl2 = st.columns(2)
                with gl1:
                    st.link_button("🔍 Open in Google Search AI Mode ↗", google_ai_url, use_container_width=True)
                with gl2:
                    st.link_button("✨ Open Gemini Web (No API Key) ↗", "https://gemini.google.com/app", use_container_width=True)
                st.caption("Copy full context prompt (1-click copy icon on top-right) if you want to paste into Gemini Web:")
                st.code(full_prompt, language="text")
            elif not resolved_ai_key:
                st.warning(f"Please enter your API Key for {selected_ai} above (or add `{cfg_ai['secret_name']}` to Secrets).")
            else:
                with st.spinner(f"{selected_ai.split('(')[0].strip()} is analyzing your live positions & market data..."):
                    ok_g, ans_g = ask_ai_strategist(
                        provider=selected_ai,
                        api_key=resolved_ai_key,
                        user_prompt=active_prompt,
                        context_text=ctx,
                        chat_history=st.session_state["gemini_chat"],
                    )
                if ok_g:
                    st.session_state["gemini_chat"].append({"role": "user", "content": active_prompt})
                    st.session_state["gemini_chat"].append({"role": "assistant", "content": ans_g})
                else:
                    st.error(ans_g)

        for msg in st.session_state["gemini_chat"][-6:]:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])

    st.markdown("---")

    # --- SUBSECTION: CAPITAL ALLOCATION & MARGIN MULTIPLIER CALCULATOR ---
    from core.institutional import InstitutionalAdvisor

    st.subheader("💰 Capital Allocation & Margin Multiplier Calculator")
    st.caption(
        "Track your active NIFTY positions above against your total deployed option-selling capital, "
        "safe cash reserve, and hedged vs. naked lot capacity."
    )
    cap_val = st.slider(
        "Your Trading Capital Dedicated to Option Selling (₹)",
        min_value=1_000_000,
        max_value=50_000_000,
        value=5_000_000,
        step=500_000,
        format="₹%d",
        key="cap_calc_slider",
    )
    c_res = InstitutionalAdvisor.calculate_capital_and_margin(cap_val, ltp)

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.markdown(
            f"<div class='metric-container' style='border-top:3px solid #2563eb;padding:12px 14px;'>"
            f"<div class='metric-label'>Capital Pool</div>"
            f"<div class='metric-val' style='font-size:1.2rem;'>{format_inr(c_res['capital_inr'])}</div></div>",
            unsafe_allow_html=True,
        )
    with c2:
        st.markdown(
            f"<div class='metric-container' style='border-top:3px solid #16a34a;padding:12px 14px;'>"
            f"<div class='metric-label'>Safe Deploy (75%)</div>"
            f"<div class='metric-val' style='font-size:1.2rem;'>{format_inr(c_res['safe_deploy_capital'])}</div></div>",
            unsafe_allow_html=True,
        )
    with c3:
        st.markdown(
            f"<div class='metric-container' style='border-top:3px solid #d97706;padding:12px 14px;'>"
            f"<div class='metric-label'>Naked (~₹1.25L/lot)</div>"
            f"<div class='metric-val' style='font-size:1.2rem;'>{c_res['naked_max_lots']} lots</div></div>",
            unsafe_allow_html=True,
        )
    with c4:
        st.markdown(
            f"<div class='metric-container' style='border-top:3px solid #059669;padding:12px 14px;'>"
            f"<div class='metric-label'>Hedged ({c_res['capacity_multiplier']}x More)</div>"
            f"<div class='metric-val' style='font-size:1.2rem;color:#059669;'>{c_res['hedged_max_lots']} lots</div></div>",
            unsafe_allow_html=True,
        )

    st.markdown(
        f"""
        <div class="breakeven-corridor" style="text-align: left; padding: 12px 18px;">
            <div style="font-size: 0.9rem; color: #0f172a; font-weight: 600;">
                💡 <b>Institutional Efficiency Summary:</b>
            </div>
            <div style="font-size: 0.85rem; color: #334155; margin-top: 4px;">
                With <b>{format_inr(cap_val)}</b>, deploying naked strangles restricts you to only <b>{c_res['naked_max_lots']} lots</b> with unlimited gap risk.
                By converting to an <b>Institutional Defined-Risk Iron Condor</b> with cheap protection wings, your safe deployment expands to <b>{c_res['hedged_max_lots']} lots ({c_res['capacity_multiplier']}x larger size)</b>,
                saving <b>{c_res['margin_saved_pct']}% exchange margin</b> while leaving a 25% cash buffer ({format_inr(cap_val * 0.25)}) against intraday volatility spikes.
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

with ws_tab3:
    # --- SECTION: INSTITUTIONAL LARGE-QUANTITY OPTION SELLER DESK ---
    st.subheader("🏛️ Institutional Desk: Large-Quantity Option Selling (Heavy Lot Sizing)")
    st.caption(
        "Strategic execution framework for deploying 50 to 1,000+ lots: order slicing (NSE freeze limit: 1,800 units / 72 lots), "
        "strike depth grading, margin relief via wings & dynamic adjustment protocols."
    )

    inst_tab1, inst_tab2, inst_tab3 = st.tabs([
        "🛡️ Hedged Large-Lot Playbook",
        "💧 Strike Liquidity & Slicing",
        "🔄 Systematic Adjustment Protocol",
    ])

    with inst_tab1:
        h_col1, h_col2 = st.columns(2)
        with h_col1:
            st.markdown(
                f"""
                <div class="strike-card" style="border-left: 4px solid #16a34a;">
                    <div class="strike-title">
                        <span>1. Defined-Risk Institutional Iron Condor</span>
                        <span style="font-size: 0.8rem; color: #059669; background: rgba(0,230,118,0.1); padding: 2px 8px; border-radius: 4px;">Recommended for 100+ Lots</span>
                    </div>
                    <div style="font-size: 0.9rem; color: #334155; margin-bottom: 8px;">
                        <b>Structure:</b> Sell {curr_rec['sell_ce']} CE & {curr_rec['sell_pe']} PE | Buy {curr_rec['hedge_ce']} CE & {curr_rec['hedge_pe']} PE (Wings)
                    </div>
                    <div style="font-size: 0.85rem; color: #64748b; line-height: 1.5;">
                        • <b>Overnight Tail-Risk Protection:</b> Unhedged strangles risk unlimited loss on 300+ pt freak gap-openings. Wings strictly cap max possible loss.<br>
                        • <b>Massive Margin Relief:</b> Margin drops from <b>₹1.25 Lakhs</b> (Naked) to <b>~₹38,000</b> per lot (Hedged). Enables <b>3.3x capital efficiency</b>.<br>
                        • <b>Regulatory Safety:</b> Fully compliant with SEBI peak margin rules; eliminates broker margin penalty spikes during midday IV expansion.
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        with h_col2:
            st.markdown(
                f"""
                <div class="strike-card" style="border-left: 4px solid #d97706;">
                    <div class="strike-title">
                        <span>2. 1:2 Credit Ratio Spread (Directional Drift)</span>
                        <span style="font-size: 0.8rem; color: #d97706; background: rgba(217, 119, 6, 0.12); padding: 2px 8px; border-radius: 4px;">Zero Opposite Risk</span>
                    </div>
                    <div style="font-size: 0.9rem; color: #334155; margin-bottom: 8px;">
                        <b>Structure:</b> Buy 1x Near-OTM ({curr_rec['sell_ce'] - 50} CE) & Sell 2x Far-OTM ({curr_rec['sell_ce']} CE)
                    </div>
                    <div style="font-size: 0.85rem; color: #64748b; line-height: 1.5;">
                        • <b>Zero Risk on Reversal:</b> If NIFTY reverses and tanks, the position retains net credit with zero downside risk.<br>
                        • <b>Sweet Spot P&L Peak:</b> Maximum profit is achieved if NIFTY expires right at the sold short strike.<br>
                        • <b>Ideal for Trending Breakouts:</b> Deploy Bull Put 1:2 Ratios when heavyweights surge together with RVOL > 1.8x.
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    with inst_tab2:
        ce_liq = InstitutionalAdvisor.evaluate_strike_liquidity(curr_rec.get("ce_oi", 0))
        pe_liq = InstitutionalAdvisor.evaluate_strike_liquidity(curr_rec.get("pe_oi", 0))

        st.markdown("**Live Strike Execution Depth (Current Expiry Recommendations)**")
        l_col1, l_col2 = st.columns(2)
        with l_col1:
            st.markdown(
                f"""
                <div class="strike-card" style="padding: 14px 16px;">
                    <div style="display: flex; justify-content: space-between;">
                        <b>Sell {curr_rec['sell_ce']} CE</b>
                        <span style="color: {ce_liq['color']}; font-weight: 700; font-size: 0.85rem;">{ce_liq['badge']}</span>
                    </div>
                    <div style="font-size: 0.82rem; color: #64748b; margin-top: 4px;">
                        Open Interest: <b>{curr_rec.get('ce_oi', 0):,} contracts</b> | Expected Slippage: <b>{ce_liq['slippage_risk']}</b>
                    </div>
                    <div style="font-size: 0.8rem; color: #334155; margin-top: 4px;">{ce_liq['comment']}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with l_col2:
            st.markdown(
                f"""
                <div class="strike-card" style="padding: 14px 16px;">
                    <div style="display: flex; justify-content: space-between;">
                        <b>Sell {curr_rec['sell_pe']} PE</b>
                        <span style="color: {pe_liq['color']}; font-weight: 700; font-size: 0.85rem;">{pe_liq['badge']}</span>
                    </div>
                    <div style="font-size: 0.82rem; color: #64748b; margin-top: 4px;">
                        Open Interest: <b>{curr_rec.get('pe_oi', 0):,} contracts</b> | Expected Slippage: <b>{pe_liq['slippage_risk']}</b>
                    </div>
                    <div style="font-size: 0.8rem; color: #334155; margin-top: 4px;">{pe_liq['comment']}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        st.markdown("**⚡ NSE Freeze Limit Order Slicing Calculator**")
        test_lots = st.select_slider(
            "Select Planned Quantity to Deploy (Lots)",
            options=[20, 50, 100, 200, 300, 500, 750, 1000, 1500, 2000],
            value=200,
            key="slice_lots_slider",
        )
        s_calc = InstitutionalAdvisor.calculate_order_slicing(test_lots)
        s1, s2, s3, s4 = st.columns(4)
        s1.metric("Total Contracts", f"{s_calc['total_quantity']:,} units")
        s2.metric("NSE Order Freeze Limit", f"{s_calc['freeze_limit_per_order']:,} units")
        s3.metric("Required Slices", f"{s_calc['num_slices']} orders")
        s4.metric("Per-Slice Size", f"{s_calc['slice_size_lots']} lots ({s_calc['slice_size_qty']:,} qty)")
        st.info(f"💡 **Execution Rule:** {s_calc['execution_tip']}")

    with inst_tab3:
        st.markdown("**Systematic 3-Phase Adjustment Protocol (When NIFTY Tests Your Sold Legs)**")
        adj_steps = InstitutionalAdvisor.get_institutional_adjustment_playbook(
            spot=ltp,
            sell_ce=curr_rec['sell_ce'],
            sell_pe=curr_rec['sell_pe'],
            ce_ltp=curr_rec['ce_ltp'],
            pe_ltp=curr_rec['pe_ltp'],
        )
        for step in adj_steps:
            st.markdown(
                f"""
                <div class="strike-card" style="margin-bottom: 12px; padding: 14px 18px;">
                    <div style="font-weight: 700; color: #2563eb; font-size: 0.95rem; margin-bottom: 4px;">{step['step']}</div>
                    <div style="font-size: 0.85rem; color: #d97706; margin-bottom: 4px;"><b>Trigger:</b> {step['trigger']}</div>
                    <div style="font-size: 0.85rem; color: #0f172a; margin-bottom: 4px;"><b>Action:</b> {step['action']}</div>
                    <div style="font-size: 0.8rem; color: #64748b;"><b>Objective:</b> {step['goal']}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    st.markdown("---")

    # --- SECTION: TECHNICAL INDICATOR RADAR FOR OPTION SELLERS ---
    st.subheader("📈 Technical Indicator Radar & Option Seller Levels")
    st.caption(
        "Mathematical and derivatives indicator levels translated into plain-English definitions and "
        "specific tactical recommendations for option selling, strike placement, and gamma defense."
    )

    cpr_d = tech_data["cpr"]
    cam_d = tech_data["camarilla"]
    rsi_d = tech_data["rsi"]
    adx_d = tech_data["adx"]
    bb_d = tech_data["bollinger"]
    atr_d = tech_data["atr"]
    ma_d = tech_data["ma"]

    # Top 4-Metric Pulse Row
    t_col1, t_col2, t_col3, t_col4 = st.columns(4)

    with t_col1:
        st.markdown(
            f"""
            <div class="metric-container" style="border-top: 3px solid {cpr_d['color']};">
                <div class="metric-label">Central Pivot Range (CPR)</div>
                <div class="metric-val" style="font-size: 1.3rem;">{cpr_d['width_pts']:.1f} pts</div>
                <div class="metric-sub" style="color: {cpr_d['color']};">{cpr_d['badge']}</div>
                <div style="font-size: 0.75rem; color: #64748b; margin-top: 4px;">Pivot: ₹{cpr_d['pivot']:,.1f}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with t_col2:
        st.markdown(
            f"""
            <div class="metric-container" style="border-top: 3px solid {cam_d['color']};">
                <div class="metric-label">Camarilla Iron Condor Range</div>
                <div class="metric-val" style="font-size: 1.3rem;">₹{cam_d['l3']:,.0f} - ₹{cam_d['h3']:,.0f}</div>
                <div class="metric-sub" style="color: {cam_d['color']};">{cam_d['badge']}</div>
                <div style="font-size: 0.75rem; color: #64748b; margin-top: 4px;">Corridor: {cam_d['range_pts']:.0f} pts</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with t_col3:
        st.markdown(
            f"""
            <div class="metric-container" style="border-top: 3px solid {adx_d['color']};">
                <div class="metric-label">Trend Strength (ADX 14)</div>
                <div class="metric-val" style="font-size: 1.3rem;">{adx_d['value']:.1f}</div>
                <div class="metric-sub" style="color: {adx_d['color']};">{adx_d['badge']}</div>
                <div style="font-size: 0.75rem; color: #64748b; margin-top: 4px;">Threshold: &lt; 20 Sideways | &gt; 25 Trend</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with t_col4:
        st.markdown(
            f"""
            <div class="metric-container" style="border-top: 3px solid {rsi_d['color']};">
                <div class="metric-label">Momentum (RSI 14)</div>
                <div class="metric-val" style="font-size: 1.3rem;">{rsi_d['value']:.1f}</div>
                <div class="metric-sub" style="color: {rsi_d['color']};">{rsi_d['badge']}</div>
                <div style="font-size: 0.75rem; color: #64748b; margin-top: 4px;">ATR Buffer: ±{atr_d['safe_strike_buffer_pts']} pts</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    tech_tab1, tech_tab2, tech_tab3 = st.tabs([
        "🎯 Pivot Ranges (CPR & Camarilla)",
        "🌊 Volatility & Statistical Boundaries (Bollinger & ATR)",
        "⚡ Trend Direction & Moving Averages (ADX, RSI, EMAs)",
    ])

    with tech_tab1:
        p_c1, p_c2 = st.columns(2)
        with p_c1:
            st.markdown(
                f"""
                <div class="strike-card" style="border-left: 4px solid {cpr_d['color']};">
                    <div class="strike-title">
                        <span>1. Central Pivot Range (CPR)</span>
                        <span style="font-size: 0.8rem; color: {cpr_d['color']}; background: #eef2f6; padding: 2px 8px; border-radius: 4px;">{cpr_d['badge']}</span>
                    </div>
                    <div style="font-size: 0.85rem; color: #64748b; margin-bottom: 8px;">
                        <b>Simple Meaning:</b> {cpr_d['simple_term']}
                    </div>
                    <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px; margin-bottom: 12px; text-align: center;">
                        <div style="background: #f1f5f9; border: 1px solid #e2e8f0; padding: 8px; border-radius: 4px;">
                            <div style="font-size: 0.75rem; color: #64748b;">TC (Top)</div>
                            <div style="font-size: 1rem; font-weight: 700; color: #0f172a;">₹{cpr_d['top']:,.1f}</div>
                        </div>
                        <div style="background: #f1f5f9; border: 1px solid #e2e8f0; padding: 8px; border-radius: 4px;">
                            <div style="font-size: 0.75rem; color: #64748b;">Pivot (P)</div>
                            <div style="font-size: 1rem; font-weight: 700; color: #2563eb;">₹{cpr_d['pivot']:,.1f}</div>
                        </div>
                        <div style="background: #f1f5f9; border: 1px solid #e2e8f0; padding: 8px; border-radius: 4px;">
                            <div style="font-size: 0.75rem; color: #64748b;">BC (Bottom)</div>
                            <div style="font-size: 1rem; font-weight: 700; color: #0f172a;">₹{cpr_d['bottom']:,.1f}</div>
                        </div>
                    </div>
                    <div style="font-size: 0.85rem; color: #0f172a; background: #f8fafc; padding: 10px; border-radius: 6px; border: 1px solid #e2e8f0;">
                        <b>💡 Option Seller Rule:</b><br>{cpr_d['suggestion']}
                    </div>
                    <div style="font-size: 0.8rem; color: #64748b; margin-top: 8px; display: flex; justify-content: space-between;">
                        <span><b>Classic R1:</b> ₹{cpr_d['r1']:,.0f} | <b>R2:</b> ₹{cpr_d['r2']:,.0f}</span>
                        <span><b>Classic S1:</b> ₹{cpr_d['s1']:,.0f} | <b>S2:</b> ₹{cpr_d['s2']:,.0f}</span>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        with p_c2:
            st.markdown(
                f"""
                <div class="strike-card" style="border-left: 4px solid {cam_d['color']};">
                    <div class="strike-title">
                        <span>2. Camarilla Intraday Matrix</span>
                        <span style="font-size: 0.8rem; color: {cam_d['color']}; background: #eef2f6; padding: 2px 8px; border-radius: 4px;">{cam_d['badge']}</span>
                    </div>
                    <div style="font-size: 0.85rem; color: #64748b; margin-bottom: 8px;">
                        <b>Simple Meaning:</b> {cam_d['simple_term']}
                    </div>
                    <div style="display: grid; grid-template-columns: 1fr 1fr 1fr 1fr; gap: 6px; margin-bottom: 12px; text-align: center;">
                        <div style="background: #f1f5f9; border: 1px solid #e2e8f0; padding: 8px 4px; border-radius: 4px;">
                            <div style="font-size: 0.7rem; color: #ff5252;">H4 (Breakout)</div>
                            <div style="font-size: 0.95rem; font-weight: 700; color: #0f172a;">₹{cam_d['h4']:,.0f}</div>
                        </div>
                        <div style="background: #f1f5f9; border: 1px solid #e2e8f0; padding: 8px 4px; border-radius: 4px;">
                            <div style="font-size: 0.7rem; color: #d97706;">H3 (Sell CE)</div>
                            <div style="font-size: 0.95rem; font-weight: 700; color: #059669;">₹{cam_d['h3']:,.0f}</div>
                        </div>
                        <div style="background: #f1f5f9; border: 1px solid #e2e8f0; padding: 8px 4px; border-radius: 4px;">
                            <div style="font-size: 0.7rem; color: #d97706;">L3 (Sell PE)</div>
                            <div style="font-size: 0.95rem; font-weight: 700; color: #ff5252;">₹{cam_d['l3']:,.0f}</div>
                        </div>
                        <div style="background: #f1f5f9; border: 1px solid #e2e8f0; padding: 8px 4px; border-radius: 4px;">
                            <div style="font-size: 0.7rem; color: #ff5252;">L4 (Breakdown)</div>
                            <div style="font-size: 0.95rem; font-weight: 700; color: #0f172a;">₹{cam_d['l4']:,.0f}</div>
                        </div>
                    </div>
                    <div style="font-size: 0.85rem; color: #0f172a; background: #f8fafc; padding: 10px; border-radius: 6px; border: 1px solid #e2e8f0;">
                        <b>💡 Option Seller Rule:</b><br>{cam_d['suggestion']}
                    </div>
                    <div style="font-size: 0.8rem; color: #64748b; margin-top: 8px;">
                        🛡️ <b>Stop-Loss Rule:</b> If a 15-min candle closes beyond H4 (₹{cam_d['h4']:,.0f}) or L4 (₹{cam_d['l4']:,.0f}), square off or immediately hedge short legs.
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    with tech_tab2:
        v_c1, v_c2 = st.columns(2)
        with v_c1:
            st.markdown(
                f"""
                <div class="strike-card" style="border-left: 4px solid {bb_d['color']};">
                    <div class="strike-title">
                        <span>1. Bollinger Bands (20-Period, 2-SD)</span>
                        <span style="font-size: 0.8rem; color: {bb_d['color']}; background: #eef2f6; padding: 2px 8px; border-radius: 4px;">{bb_d['badge']}</span>
                    </div>
                    <div style="font-size: 0.85rem; color: #64748b; margin-bottom: 8px;">
                        <b>Simple Meaning:</b> {bb_d['simple_term']} (Bandwidth: <b>{bb_d['bandwidth_pct']}%</b>)
                    </div>
                    <div style="display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px; margin-bottom: 12px; text-align: center;">
                        <div style="background: #f1f5f9; border: 1px solid #e2e8f0; padding: 8px; border-radius: 4px;">
                            <div style="font-size: 0.75rem; color: #ff5252;">Upper (+2σ Ceiling)</div>
                            <div style="font-size: 1rem; font-weight: 700; color: #0f172a;">₹{bb_d['upper']:,.1f}</div>
                        </div>
                        <div style="background: #f1f5f9; border: 1px solid #e2e8f0; padding: 8px; border-radius: 4px;">
                            <div style="font-size: 0.75rem; color: #64748b;">Middle (20 SMA)</div>
                            <div style="font-size: 1rem; font-weight: 700; color: #2563eb;">₹{bb_d['middle']:,.1f}</div>
                        </div>
                        <div style="background: #f1f5f9; border: 1px solid #e2e8f0; padding: 8px; border-radius: 4px;">
                            <div style="font-size: 0.75rem; color: #059669;">Lower (-2σ Floor)</div>
                            <div style="font-size: 1rem; font-weight: 700; color: #0f172a;">₹{bb_d['lower']:,.1f}</div>
                        </div>
                    </div>
                    <div style="font-size: 0.85rem; color: #0f172a; background: #f8fafc; padding: 10px; border-radius: 6px; border: 1px solid #e2e8f0;">
                        <b>💡 Option Seller Rule:</b><br>{bb_d['suggestion']}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        with v_c2:
            st.markdown(
                f"""
                <div class="strike-card" style="border-left: 4px solid #2563eb;">
                    <div class="strike-title">
                        <span>2. Average True Range (ATR 14)</span>
                        <span style="font-size: 0.8rem; color: #2563eb; background: rgba(100,181,246,0.1); padding: 2px 8px; border-radius: 4px;">±{atr_d['value']:.1f} pts Daily Move</span>
                    </div>
                    <div style="font-size: 0.85rem; color: #64748b; margin-bottom: 8px;">
                        <b>Simple Meaning:</b> {atr_d['simple_term']}
                    </div>
                    <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 12px; text-align: center;">
                        <div style="background: #f1f5f9; border: 1px solid #e2e8f0; padding: 8px; border-radius: 4px;">
                            <div style="font-size: 0.75rem; color: #64748b;">14-Day ATR Range</div>
                            <div style="font-size: 1rem; font-weight: 700; color: #0f172a;">±{atr_d['value']:.1f} pts</div>
                        </div>
                        <div style="background: #f1f5f9; border: 1px solid #e2e8f0; padding: 8px; border-radius: 4px;">
                            <div style="font-size: 0.75rem; color: #059669;">Min Safe Strike Buffer (1.25x)</div>
                            <div style="font-size: 1rem; font-weight: 700; color: #059669;">{atr_d['safe_strike_buffer_pts']} pts</div>
                        </div>
                    </div>
                    <div style="font-size: 0.85rem; color: #0f172a; background: #f8fafc; padding: 10px; border-radius: 6px; border: 1px solid #e2e8f0;">
                        <b>💡 Option Seller Rule:</b><br>{atr_d['suggestion']}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    with tech_tab3:
        m_c1, m_c2, m_c3 = st.columns(3)
        with m_c1:
            st.markdown(
                f"""
                <div class="strike-card" style="border-left: 4px solid {adx_d['color']};">
                    <div class="strike-title">
                        <span>1. ADX (14) Trend Strength</span>
                    </div>
                    <div style="font-size: 1.5rem; font-weight: 700; color: {adx_d['color']}; margin: 6px 0;">
                        {adx_d['value']:.1f} <span style="font-size: 0.85rem; font-weight: 500;">({adx_d['badge']})</span>
                    </div>
                    <div style="font-size: 0.82rem; color: #64748b; margin-bottom: 8px;">
                        <b>Simple Meaning:</b> {adx_d['simple_term']}
                    </div>
                    <div style="font-size: 0.83rem; color: #0f172a; background: #f8fafc; padding: 8px; border-radius: 6px; border: 1px solid #e2e8f0;">
                        <b>💡 Seller Rule:</b><br>{adx_d['suggestion']}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        with m_c2:
            st.markdown(
                f"""
                <div class="strike-card" style="border-left: 4px solid {rsi_d['color']};">
                    <div class="strike-title">
                        <span>2. RSI (14) Momentum</span>
                    </div>
                    <div style="font-size: 1.5rem; font-weight: 700; color: {rsi_d['color']}; margin: 6px 0;">
                        {rsi_d['value']:.1f} <span style="font-size: 0.85rem; font-weight: 500;">({rsi_d['badge']})</span>
                    </div>
                    <div style="font-size: 0.82rem; color: #64748b; margin-bottom: 8px;">
                        <b>Simple Meaning:</b> {rsi_d['simple_term']}
                    </div>
                    <div style="font-size: 0.83rem; color: #0f172a; background: #f8fafc; padding: 8px; border-radius: 6px; border: 1px solid #e2e8f0;">
                        <b>💡 Seller Rule:</b><br>{rsi_d['suggestion']}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        with m_c3:
            st.markdown(
                f"""
                <div class="strike-card" style="border-left: 4px solid {ma_d['color']};">
                    <div class="strike-title">
                        <span>3. Moving Averages (Trend)</span>
                    </div>
                    <div style="font-size: 1rem; font-weight: 700; color: {ma_d['color']}; margin: 6px 0;">
                        {ma_d['badge']}
                    </div>
                    <div style="font-size: 0.8rem; color: #64748b; margin-bottom: 6px;">
                        20 EMA: <b>₹{ma_d['ema20']:,.0f}</b> | 50 EMA: <b>₹{ma_d['ema50']:,.0f}</b>
                    </div>
                    <div style="font-size: 0.82rem; color: #64748b; margin-bottom: 8px;">
                        <b>Simple Meaning:</b> {ma_d['simple_term']}
                    </div>
                    <div style="font-size: 0.83rem; color: #0f172a; background: #f8fafc; padding: 8px; border-radius: 6px; border: 1px solid #e2e8f0;">
                        <b>💡 Seller Rule:</b><br>{ma_d['suggestion']}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    st.markdown("---")

    # --- SECTION: GLOBAL MACRO, GEOPOLITICS & MARKET EVENTS RADAR ---
    st.subheader("🌐 Global Macro, Geopolitics & Event Radar")
    st.caption(
        "Option sellers don't get hurt by normal technical pullbacks; they get hurt by overnight gap-openings and sudden volatility spikes. "
        "Track live macro catalysts, high-impact central bank events, and geopolitical developments that dictate gap risk."
    )

    m_rates = macro_data.get("rates", {})
    m_news = macro_data.get("news", [])
    m_cal = macro_data.get("calendar", [])
    m_fii = macro_data.get("fii_rules", {})
    m_global = macro_data.get("global_markets", [])
    m_earnings = macro_data.get("upcoming_earnings", [])
    m_gf_summary = macro_data.get("gf_summary", "")
    m_gf_live = macro_data.get("gf_live", False)
    m_updated = macro_data.get("last_updated", "")

    # 5 Core Global Macro Ticker Cards
    r_c1, r_c2, r_c3, r_c4, r_c5 = st.columns(5)

    # 1. Brent Crude
    brent = m_rates.get("brent", {})
    with r_c1:
        b_chg = brent.get("pChange", 0.0)
        b_sign = "+" if b_chg >= 0 else ""
        st.markdown(
            f"""
            <div class="metric-container" style="border-top: 3px solid {brent.get('color', '#64748b')}; padding: 12px 14px;">
                <div class="metric-label" style="display: flex; justify-content: space-between;">
                    <span>Brent Crude</span>
                    <span style="font-size: 0.7rem; color: #64748b;">USD/bbl</span>
                </div>
                <div class="metric-val" style="font-size: 1.35rem;">${brent.get('price', 0.0):.2f}</div>
                <div class="metric-sub" style="color: {brent.get('color', '#64748b')};">{b_sign}{b_chg:.2f}%</div>
                <div style="font-size: 0.72rem; color: #64748b; margin-top: 4px;">{brent.get('status', '')}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # 2. US Dollar Index (DXY)
    dxy = m_rates.get("dxy", {})
    with r_c2:
        d_chg = dxy.get("pChange", 0.0)
        d_sign = "+" if d_chg >= 0 else ""
        st.markdown(
            f"""
            <div class="metric-container" style="border-top: 3px solid {dxy.get('color', '#64748b')}; padding: 12px 14px;">
                <div class="metric-label" style="display: flex; justify-content: space-between;">
                    <span>Dollar Index</span>
                    <span style="font-size: 0.7rem; color: #64748b;">DXY</span>
                </div>
                <div class="metric-val" style="font-size: 1.35rem;">{dxy.get('price', 0.0):.2f}</div>
                <div class="metric-sub" style="color: {dxy.get('color', '#64748b')};">{d_sign}{d_chg:.2f}%</div>
                <div style="font-size: 0.72rem; color: #64748b; margin-top: 4px;">{dxy.get('status', '')}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # 3. USD / INR
    usdinr = m_rates.get("usdinr", {})
    with r_c3:
        u_chg = usdinr.get("pChange", 0.0)
        u_sign = "+" if u_chg >= 0 else ""
        st.markdown(
            f"""
            <div class="metric-container" style="border-top: 3px solid {usdinr.get('color', '#64748b')}; padding: 12px 14px;">
                <div class="metric-label" style="display: flex; justify-content: space-between;">
                    <span>USD / INR</span>
                    <span style="font-size: 0.7rem; color: #64748b;">Rupee</span>
                </div>
                <div class="metric-val" style="font-size: 1.35rem;">₹{usdinr.get('price', 0.0):.2f}</div>
                <div class="metric-sub" style="color: {usdinr.get('color', '#64748b')};">{u_sign}{u_chg:.2f}%</div>
                <div style="font-size: 0.72rem; color: #64748b; margin-top: 4px;">{usdinr.get('status', '')}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # 4. US 10-Yr Yield
    us10y = m_rates.get("us10y", {})
    with r_c4:
        y_chg = us10y.get("pChange", 0.0)
        y_sign = "+" if y_chg >= 0 else ""
        st.markdown(
            f"""
            <div class="metric-container" style="border-top: 3px solid {us10y.get('color', '#64748b')}; padding: 12px 14px;">
                <div class="metric-label" style="display: flex; justify-content: space-between;">
                    <span>US 10Y Yield</span>
                    <span style="font-size: 0.7rem; color: #64748b;">Treasury</span>
                </div>
                <div class="metric-val" style="font-size: 1.35rem;">{us10y.get('price', 0.0):.2f}%</div>
                <div class="metric-sub" style="color: {us10y.get('color', '#64748b')};">{y_sign}{y_chg:.2f}%</div>
                <div style="font-size: 0.72rem; color: #64748b; margin-top: 4px;">{us10y.get('status', '')}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # 5. India VIX
    vix = m_rates.get("vix", {})
    with r_c5:
        v_chg = vix.get("pChange", 0.0)
        v_sign = "+" if v_chg >= 0 else ""
        st.markdown(
            f"""
            <div class="metric-container" style="border-top: 3px solid {vix.get('color', '#64748b')}; padding: 12px 14px;">
                <div class="metric-label" style="display: flex; justify-content: space-between;">
                    <span>India VIX</span>
                    <span style="font-size: 0.7rem; color: #64748b;">Volatility</span>
                </div>
                <div class="metric-val" style="font-size: 1.35rem;">{vix.get('price', 0.0):.2f}</div>
                <div class="metric-sub" style="color: {vix.get('color', '#64748b')};">{v_sign}{v_chg:.2f}%</div>
                <div style="font-size: 0.72rem; color: #64748b; margin-top: 4px;">{vix.get('status', '')}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # Google Finance Live Global Summary & Benchmarks Strip
    if m_gf_summary or m_global:
        gf_badge = (
            f"<span style='color:#059669; font-weight:600;'>🟢 Live via Google Finance</span>"
            if m_gf_live
            else "<span style='color:#d97706; font-weight:600;'>🟡 Cached Macro Snapshot</span>"
        )
        pills_html = ""
        for gm in m_global:
            # For CBOE VIX, higher is risk-off (red); for indices, positive is green
            is_vix = "VIX" in gm["name"]
            if is_vix:
                p_color = "#ff5252" if gm["pct"] > 0 else "#16a34a"
            else:
                p_color = "#16a34a" if gm["pct"] >= 0 else "#ff5252"
            pills_html += (
                f"<div style='background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; "
                f"padding: 6px 10px; min-width: 115px; flex: 1;'>"
                f"<div style='font-size: 0.72rem; color: #64748b;'>{gm['name']}</div>"
                f"<div style='font-size: 0.88rem; font-weight: 700; color: #0f172a;'>{gm['price']} "
                f"<span style='font-size: 0.76rem; color: {p_color}; font-weight: 600;'>({gm['pct_str']})</span></div>"
                f"</div>"
            )

        gf_card_html = (
            f'<div class="strike-card" style="padding: 12px 16px; margin-top: 10px; margin-bottom: 12px; border-left: 4px solid #2563eb;">'
            f'<div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; flex-wrap: wrap; gap: 6px;">'
            f'<span style="font-size: 0.86rem; font-weight: 700; color: #0f172a;">🌍 Google Finance Global Macro Summary</span>'
            f'<span style="font-size: 0.74rem; color: #64748b;">{gf_badge} • Updated {m_updated} IST • <a href="https://www.google.com/finance/" target="_blank" style="color: #2563eb; text-decoration: none;">google.com/finance ↗</a></span>'
            f'</div>'
            f'<div style="font-size: 0.84rem; color: #334155; line-height: 1.5; margin-bottom: 10px;">{m_gf_summary}</div>'
            f'<div style="display: flex; gap: 8px; flex-wrap: wrap;">{pills_html}</div>'
            f'</div>'
        )
        st.markdown(gf_card_html, unsafe_allow_html=True)

    macro_tab1, macro_tab2, macro_tab3 = st.tabs([
        "📅 High-Impact Event & Central Bank Calendar",
        "📰 Live Market & Geopolitical Headlines",
        "🏦 FII / DII Derivatives Positioning Guide",
    ])

    with macro_tab1:
        if m_earnings:
            st.markdown("**📊 Live Upcoming Corporate Earnings (via Google Finance)**")
            e_cols = st.columns(min(3, len(m_earnings)))
            for idx, earn in enumerate(m_earnings):
                with e_cols[idx % len(e_cols)]:
                    st.markdown(
                        f"""
                        <div class="strike-card" style="padding: 10px 14px; margin-bottom: 10px; border-left: 3px solid #2563eb;">
                            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 3px;">
                                <span style="font-size: 0.85rem; font-weight: 700; color: #0f172a;">{earn['company']}</span>
                                <span style="font-size: 0.72rem; color: #2563eb; font-weight: 600;">{earn['day']}</span>
                            </div>
                            <div style="font-size: 0.76rem; color: #64748b;">
                                {earn['quarter']} • {earn['time']}
                            </div>
                            <div style="font-size: 0.76rem; color: #334155; margin-top: 4px;">
                                EPS Est: <b>{earn['eps_est']}</b> | Rev Est: <b>{earn['rev_est']}</b>
                            </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

        st.markdown("**Major Macro & Central Bank Events Dictating Overnight Gap Risk**")
        for ev in m_cal:
            st.markdown(
                f"""
                <div class="strike-card" style="border-left: 4px solid {ev['impact_color']}; padding: 14px 18px; margin-bottom: 12px;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
                        <span style="font-size: 1.05rem; font-weight: 700; color: #0f172a;">{ev['event']}</span>
                        <span style="font-size: 0.78rem; font-weight: 700; color: {ev['impact_color']}; background: #eef2f6; padding: 2px 8px; border-radius: 4px;">{ev['impact']} IMPACT</span>
                    </div>
                    <div style="font-size: 0.82rem; color: #64748b; margin-bottom: 6px;">
                        <b>Schedule:</b> {ev['frequency']} | <b>Affected Sectors:</b> {ev['affected_sectors']}
                    </div>
                    <div style="font-size: 0.85rem; color: #334155; margin-bottom: 8px;">
                        <b>Catalyst Focus:</b> {ev['key_focus']}
                    </div>
                    <div style="font-size: 0.84rem; color: #0f172a; background: #f8fafc; padding: 10px; border-radius: 6px; border: 1px solid #e2e8f0;">
                        <b>💡 Option Seller Playbook:</b><br>{ev['seller_rule']}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    with macro_tab2:
        st.markdown("**Real-Time Market, Energy & Geopolitical Headlines (Google Finance)**")
        if m_news:
            n_col1, n_col2 = st.columns(2)
            for idx, item in enumerate(m_news):
                target_col = n_col1 if idx % 2 == 0 else n_col2
                pub_meta = f"{item['publisher']} • {item['time_ago']}" if item.get("time_ago") else item["publisher"]
                with target_col:
                    st.markdown(
                        f"""
                        <div class="strike-card" style="padding: 12px 16px; margin-bottom: 10px;">
                            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
                                <span style="font-size: 0.75rem; color: {item['tag_color']}; font-weight: 600; background: #f1f5f9; padding: 1px 6px; border-radius: 4px;">{item['tag']}</span>
                                <span style="font-size: 0.72rem; color: #64748b;">{pub_meta}</span>
                            </div>
                            <div style="font-size: 0.88rem; font-weight: 600; color: #0f172a; line-height: 1.4; margin-bottom: 6px;">
                                {item['title']}
                            </div>
                            <div style="text-align: right;">
                                <a href="{item['link']}" target="_blank" style="color: #2563eb; font-size: 0.75rem; text-decoration: none; font-weight: 600;">Read Full Story ↗</a>
                            </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
        else:
            st.info("No active market headlines reported at this time.")

    with macro_tab3:
        st.markdown("**FII Index Futures Long/Short Positioning Framework**")
        st.caption("FII positioning in index futures provides a 3-5 day leading indicator of liquidity momentum and potential short-squeeze traps.")
        for r in m_fii.get("ranges", []):
            st.markdown(
                f"""
                <div class="strike-card" style="border-left: 4px solid {r['color']}; padding: 12px 16px; margin-bottom: 10px;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
                        <span style="font-size: 0.95rem; font-weight: 700; color: #0f172a;">{r['range']}</span>
                        <span style="font-size: 0.8rem; font-weight: 700; color: {r['color']};">{r['state']}</span>
                    </div>
                    <div style="font-size: 0.85rem; color: #334155;">
                        {r['rule']}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    st.markdown("---")

    # Heavyweights Breakdown Row
    st.subheader("🏛️ Heavyweights Alignment (The Top 5 Movers)")
    st.caption(
        "HDFCBANK, RELIANCE, ICICIBANK, INFY & BHARTIARTL control ~40% of NIFTY. "
        "If they disagree, theta decay is at its best. If they align with volume, trend day risk is high."
    )

    t5_cols = st.columns(5)
    for idx, (_, row) in enumerate(market["top5_heavyweights"].iterrows()):
        with t5_cols[idx]:
            p_chg = row["pChange"]
            pts = row["points_contribution"]
            rvol = row["rvol"]
            s_class = "pos-val" if p_chg >= 0 else "neg-val"
            s_sign = "+" if p_chg >= 0 else ""

            st.markdown(
                f"""
                <div class="metric-container" style="padding: 10px 14px;">
                    <div style="display: flex; justify-content: space-between;">
                        <b>{row['symbol_clean']}</b>
                        <span style="color: #64748b; font-size: 0.75rem;">Wt: {row['weight']:.1f}%</span>
                    </div>
                    <div style="font-size: 1.15rem; font-weight: 700; margin: 4px 0;">
                        {format_inr(row['lastPrice'])}
                    </div>
                    <div style="font-size: 0.85rem;" class="{s_class}">
                        {s_sign}{p_chg:.2f}% ({s_sign}{pts:.1f} pts)
                    </div>
                    <div style="font-size: 0.75rem; color: {'#059669' if rvol >= 1.5 else '#64748b'}; margin-top: 4px;">
                        RVOL: <b>{rvol:.2f}x</b> | {row['volume_status']}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    # Visual tug-of-war chart
    st.plotly_chart(
        create_heavyweights_tug_of_war_chart(market["top5_heavyweights"]),
        use_container_width=True,
    )

    st.markdown("---")

    # --- SECTION 2: POINT CONTRIBUTION & TOP GAINERS / LOSERS ---
    st.subheader("⚖️ Point Impact vs % Movers")
    st.caption(
        "Option traders focus on **Points Contribution** rather than just % gainers. "
        "A 1% move in Reliance or HDFC Bank swings NIFTY ~25-30 pts, whereas a 4% move in a 0.7% stock barely moves Nifty 5 pts."
    )

    c_left, c_right = st.columns([1.4, 1.0])

    with c_left:
        st.plotly_chart(
            create_point_contribution_chart(market["df"], top_n=8),
            use_container_width=True,
        )

    with c_right:
        tab1, tab2 = st.tabs(["By Nifty Points Impact", "By % Change"])

        with tab1:
            st.markdown("**Top Contributors (Pulling Index UP)**")
            g_pts = market["by_points_gainers"][
                ["symbol_clean", "weight", "pChange", "points_contribution"]
            ].copy()
            g_pts.columns = ["Stock", "Weight %", "Change %", "Points Contributed"]
            st.dataframe(
                g_pts.style.format(
                    {
                        "Weight %": "{:.2f}%",
                        "Change %": "{:+.2f}%",
                        "Points Contributed": "{:+.2f} pts",
                    }
                ),
                hide_index=True,
                use_container_width=True,
            )

            st.markdown("**Top Draggers (Dragging Index DOWN)**")
            d_pts = market["by_points_draggers"][
                ["symbol_clean", "weight", "pChange", "points_contribution"]
            ].copy()
            d_pts.columns = ["Stock", "Weight %", "Change %", "Points Dragged"]
            st.dataframe(
                d_pts.style.format(
                    {
                        "Weight %": "{:.2f}%",
                        "Change %": "{:+.2f}%",
                        "Points Dragged": "{:+.2f} pts",
                    }
                ),
                hide_index=True,
                use_container_width=True,
            )

        with tab2:
            st.markdown("**Top % Gainers**")
            g_pct = market["by_pct_gainers"][
                ["symbol_clean", "weight", "lastPrice", "pChange"]
            ].copy()
            g_pct.columns = ["Stock", "Weight %", "LTP", "% Change"]
            st.dataframe(
                g_pct.style.format(
                    {
                        "Weight %": "{:.2f}%",
                        "LTP": "₹{:.2f}",
                        "% Change": "{:+.2f}%",
                    }
                ),
                hide_index=True,
                use_container_width=True,
            )

            st.markdown("**Top % Losers**")
            l_pct = market["by_pct_losers"][
                ["symbol_clean", "weight", "lastPrice", "pChange"]
            ].copy()
            l_pct.columns = ["Stock", "Weight %", "LTP", "% Change"]
            st.dataframe(
                l_pct.style.format(
                    {
                        "Weight %": "{:.2f}%",
                        "LTP": "₹{:.2f}",
                        "% Change": "{:+.2f}%",
                    }
                ),
                hide_index=True,
                use_container_width=True,
            )

    st.markdown("---")

    # --- SECTION 3: VOLUME SURGE & RVOL SCANNER ---
    st.subheader("🔥 Volume Surge & RVOL Radar")
    st.caption(
        "Relative Volume (RVOL) compares current volume to the 20-day average. "
        "RVOL > 1.8x signifies aggressive institutional positioning. High RVOL in top heavyweights warns option sellers of strong directional follow-through."
    )

    v_col1, v_col2 = st.columns([1.2, 1.0])

    with v_col1:
        st.plotly_chart(
            create_volume_surge_chart(market["volume_surges"]),
            use_container_width=True,
        )

    with v_col2:
        st.markdown("**Unusual Institutional Volume Activity**")
        if not market["volume_surges"].empty:
            v_table = market["volume_surges"][
                [
                    "symbol_clean",
                    "weight",
                    "pChange",
                    "points_contribution",
                    "volume",
                    "rvol",
                    "volume_status",
                ]
            ].copy()
            v_table["volume"] = v_table["volume"].apply(format_volume)
            v_table.columns = [
                "Stock",
                "Weight",
                "Change %",
                "Point Impact",
                "Volume",
                "RVOL",
                "Signal",
            ]
            st.dataframe(
                v_table.style.format(
                    {
                        "Weight": "{:.1f}%",
                        "Change %": "{:+.2f}%",
                        "Point Impact": "{:+.1f} pts",
                        "RVOL": "{:.2f}x",
                    }
                ),
                hide_index=True,
                use_container_width=True,
            )
        else:
            st.info("No unusual volume surges detected at this moment (All RVOL < 1.3x).")

    st.markdown("---")

    # --- SECTION 4: SECTOR CONTRIBUTION BREAKDOWN ---
    st.subheader("🏢 Sector Tug-of-War")
    st.caption(
        "NIFTY is heavily tilted towards Financial Services (~34%) and IT (~13%). "
        "When Financials rally but IT drops, NIFTY remains rangebound."
    )

    sec_col1, sec_col2 = st.columns([1.2, 1.0])

    with sec_col1:
        st.plotly_chart(
            create_sector_contribution_chart(market["sector_summary"]),
            use_container_width=True,
        )

    with sec_col2:
        st.markdown("**Sector Performance Summary**")
        sec_display = market["sector_summary"][
            [
                "sector",
                "stocks_count",
                "total_weight",
                "net_points_contribution",
                "avg_p_change",
                "advances",
                "declines",
            ]
        ].copy()
        sec_display.columns = [
            "Sector",
            "Stocks",
            "Weight %",
            "Net Points",
            "Avg %",
            "Adv",
            "Dec",
        ]
        st.dataframe(
            sec_display.style.format(
                {
                    "Weight %": "{:.1f}%",
                    "Net Points": "{:+.1f} pts",
                    "Avg %": "{:+.2f}%",
                }
            ),
            hide_index=True,
            use_container_width=True,
        )

    st.markdown("---")

    # --- SECTION 5: COMPLETE CONSTITUENT MASTER SCREENER ---
    st.subheader("📋 Complete NIFTY 50 Constituent Screener")

    filter_col1, filter_col2, filter_col3 = st.columns([1.5, 1.5, 2.0])

    with filter_col1:
        sector_filter = st.multiselect(
            "Filter by Sector",
            options=sorted(list(set(market["df"]["sector"]))),
            default=[],
        )

    with filter_col2:
        vol_filter = st.selectbox(
            "Filter by Volume Activity",
            ["All Activity", "Surges Only (RVOL ≥ 1.3x)", "High Volume (RVOL ≥ 1.8x)"],
        )

    with filter_col3:
        search_query = st.text_input("🔍 Search Stock Symbol", "")

    filtered_df = market["df"].copy()

    if sector_filter:
        filtered_df = filtered_df[filtered_df["sector"].isin(sector_filter)]

    if vol_filter == "Surges Only (RVOL ≥ 1.3x)":
        filtered_df = filtered_df[filtered_df["rvol"] >= 1.3]
    elif vol_filter == "High Volume (RVOL ≥ 1.8x)":
        filtered_df = filtered_df[filtered_df["rvol"] >= 1.8]

    if search_query:
        filtered_df = filtered_df[
            filtered_df["symbol_clean"].str.contains(search_query.upper(), na=False)
        ]

    # Sort options
    sort_by = st.selectbox(
        "Sort Table By",
        [
            "Weight (Highest first)",
            "Points Contribution (Highest first)",
            "Points Contribution (Lowest first)",
            "% Change (Gainers first)",
            "% Change (Losers first)",
            "RVOL (Highest Volume Surge first)",
        ],
        index=0,
    )

    if sort_by == "Weight (Highest first)":
        filtered_df = filtered_df.sort_values(by="weight", ascending=False)
    elif sort_by == "Points Contribution (Highest first)":
        filtered_df = filtered_df.sort_values(by="points_contribution", ascending=False)
    elif sort_by == "Points Contribution (Lowest first)":
        filtered_df = filtered_df.sort_values(by="points_contribution", ascending=True)
    elif sort_by == "% Change (Gainers first)":
        filtered_df = filtered_df.sort_values(by="pChange", ascending=False)
    elif sort_by == "% Change (Losers first)":
        filtered_df = filtered_df.sort_values(by="pChange", ascending=True)
    elif sort_by == "RVOL (Highest Volume Surge first)":
        filtered_df = filtered_df.sort_values(by="rvol", ascending=False)

    display_table = filtered_df[
        [
            "symbol_clean",
            "sector",
            "weight",
            "lastPrice",
            "change",
            "pChange",
            "points_contribution",
            "volume",
            "avg_volume_20d",
            "rvol",
            "volume_status",
        ]
    ].copy()

    display_table["volume_formatted"] = display_table["volume"].apply(format_volume)
    display_table["avg_vol_formatted"] = display_table["avg_volume_20d"].apply(
        lambda x: format_volume(int(x))
    )

    display_table = display_table.drop(columns=["volume", "avg_volume_20d"])
    display_table.columns = [
        "Symbol",
        "Sector",
        "Weight %",
        "LTP",
        "Change",
        "% Change",
        "Points Contributed",
        "RVOL",
        "Status",
        "Traded Vol",
        "20D Avg Vol",
    ]

    st.dataframe(
        display_table.style.format(
            {
                "Weight %": "{:.2f}%",
                "LTP": "₹{:.2f}",
                "Change": "{:+.2f}",
                "% Change": "{:+.2f}%",
                "Points Contributed": "{:+.2f} pts",
                "RVOL": "{:.2f}x",
            }
        ),
        hide_index=True,
        use_container_width=True,
        height=450,
    )

    st.markdown("---")

with ws_tab4:
    # --- SECTION: KITE STOCK PORTFOLIO & BUY / HOLD / SELL ANALYZER ---
    stock_analyzer = StockPortfolioAnalyzer()
    if "kite_holdings" not in st.session_state:
        st.session_state["kite_holdings"] = stock_analyzer.load_holdings()

    # Auto-sync Kite stock holdings on connect and every 30s when Auto-Sync is enabled
    if (
        _kite_k
        and _kite_t
        and (
            not st.session_state.get("kite_holdings_synced_once", False)
            or (
                st.session_state.get("kite_auto_sync", True)
                and (time.time() - st.session_state.get("kite_holdings_last_sync_ts", 0.0) >= 30.0)
            )
        )
    ):
        ok_hk, msg_hk, hk_stocks = fetch_kite_holdings(_kite_k, _kite_t)
        st.session_state["kite_holdings_synced_once"] = True
        st.session_state["kite_holdings_last_sync_ts"] = time.time()
        if ok_hk:
            st.session_state["kite_holdings"] = hk_stocks
            stock_analyzer.save_holdings(hk_stocks)
            st.session_state["kite_holdings_msg"] = f"🟢 {msg_hk} (Live Sync {time.strftime('%H:%M:%S')})"

    st.subheader("📈 My Kite Stock Portfolio & 3-Year Buy / Hold / Sell Analyzer")
    st.caption(
        "Evaluated for a **3-Year Investment Horizon**: combines live Kite holdings & P&L with ROE %, P/E, Revenue Growth, "
        "Analyst Target Upside, and 200-SMA structural trend (avoiding short-term panic sells on quality compounders)."
    )

    if st.session_state.get("kite_holdings_msg"):
        st.success(st.session_state["kite_holdings_msg"])

    hs_c1, hs_c2, hs_c3 = st.columns([1.2, 1.4, 1.0])
    with hs_c1:
        if st.button("🔄 Sync Kite Stocks Now", key="btn_sync_kite_stocks", use_container_width=True):
            if not (_kite_k and _kite_t):
                st.warning("Please sign in with **🔗 1-Click Login with Zerodha ↗** in the Active Positions section above first, or upload a Holdings CSV.")
            else:
                ok_h, msg_h, h_stocks = fetch_kite_holdings(_kite_k, _kite_t)
                if ok_h:
                    st.session_state["kite_holdings"] = h_stocks
                    stock_analyzer.save_holdings(h_stocks)
                    st.session_state["kite_holdings_msg"] = f"🟢 {msg_h} ({time.strftime('%H:%M:%S')})"
                    st.rerun()
                else:
                    st.error(msg_h)
    with hs_c2:
        with st.expander("📄 Or Upload Kite Holdings CSV / Add Stock"):
            h_tab1, h_tab2 = st.tabs(["📄 Holdings CSV", "➕ Add Stock"])
            with h_tab1:
                h_csv = st.file_uploader("Upload holdings.csv from Kite Console/Web", type=["csv"], key="h_csv_up")
                if h_csv is not None and st.button("📥 Import Holdings CSV", key="btn_import_h_csv"):
                    csv_txt = h_csv.getvalue().decode("utf-8", errors="ignore")
                    ok_hc, msg_hc, hc_stocks = parse_kite_holdings_csv(csv_txt)
                    if ok_hc and hc_stocks:
                        st.session_state["kite_holdings"] = hc_stocks
                        stock_analyzer.save_holdings(hc_stocks)
                        st.session_state["kite_holdings_msg"] = f"🟢 {msg_hc}"
                        st.rerun()
                    else:
                        st.error(msg_hc)
            with h_tab2:
                with st.form("add_manual_stock_form", clear_on_submit=True):
                    ms1, ms2, ms3 = st.columns(3)
                    with ms1:
                        m_sym = st.text_input("Symbol (e.g. HDFCBANK)", key="m_stock_sym")
                    with ms2:
                        m_qty = st.number_input("Qty", min_value=1, value=10, step=1, key="m_stock_qty")
                    with ms3:
                        m_avg = st.number_input("Avg Price ₹", min_value=1.0, value=1000.0, step=1.0, key="m_stock_avg")
                    if st.form_submit_button("➕ Add Stock", use_container_width=True) and m_sym.strip():
                        cur_list = list(st.session_state["kite_holdings"])
                        cur_list.append({
                            "symbol": m_sym.strip().upper(),
                            "exchange": "NSE",
                            "qty": int(m_qty),
                            "avg_price": float(m_avg),
                            "ltp": 0.0,
                            "pnl": 0.0,
                            "day_chg_pct": 0.0,
                        })
                        st.session_state["kite_holdings"] = cur_list
                        stock_analyzer.save_holdings(cur_list)
                        st.rerun()
    with hs_c3:
        if st.session_state["kite_holdings"] and st.button("🗑️ Clear Stocks", key="btn_clear_stocks", use_container_width=True):
            st.session_state["kite_holdings"] = []
            stock_analyzer.save_holdings([])
            st.session_state["kite_holdings_msg"] = ""
            st.rerun()

    holdings_list = st.session_state["kite_holdings"]
    if holdings_list:
        with st.spinner("Analyzing stock portfolio technicals (RSI, 20-EMA, 50-SMA, RVOL)..."):
            port_analysis = stock_analyzer.analyze_portfolio(holdings_list)

        p_stocks = port_analysis["stocks"]
        p_inv = port_analysis["total_invested"]
        p_cur = port_analysis["total_current"]
        p_pnl = port_analysis["total_pnl"]
        p_pct = port_analysis["total_pnl_pct"]
        p_counts = port_analysis["counts"]
        p_color = "#059669" if p_pnl >= 0 else "#ff5252"
        p_sign = "+" if p_pnl >= 0 else ""

        sp1, sp2, sp3, sp4 = st.columns(4)
        with sp1:
            st.markdown(
                f"<div class='metric-container' style='border-top:3px solid #2563eb;padding:12px 14px;'>"
                f"<div class='metric-label'>Invested Value</div>"
                f"<div class='metric-val' style='font-size:1.35rem;'>₹{p_inv:,.0f}</div>"
                f"<div style='font-size:0.74rem;color:#64748b;'>{len(p_stocks)} Stock(s)</div></div>",
                unsafe_allow_html=True,
            )
        with sp2:
            st.markdown(
                f"<div class='metric-container' style='border-top:3px solid #2563eb;padding:12px 14px;'>"
                f"<div class='metric-label'>Current Value</div>"
                f"<div class='metric-val' style='font-size:1.35rem;'>₹{p_cur:,.0f}</div>"
                f"<div style='font-size:0.74rem;color:#64748b;'>Live Market Value</div></div>",
                unsafe_allow_html=True,
            )
        with sp3:
            st.markdown(
                f"<div class='metric-container' style='border-top:3px solid {p_color};padding:12px 14px;'>"
                f"<div class='metric-label'>Portfolio P&L</div>"
                f"<div class='metric-val' style='font-size:1.35rem;color:{p_color};'>{p_sign}₹{p_pnl:,.0f}</div>"
                f"<div style='font-size:0.74rem;color:{p_color};'>{p_sign}{p_pct:.2f}% Overall</div></div>",
                unsafe_allow_html=True,
            )
        with sp4:
            st.markdown(
                f"<div class='metric-container' style='border-top:3px solid #059669;padding:12px 14px;'>"
                f"<div class='metric-label'>AI / Technical Signals</div>"
                f"<div class='metric-val' style='font-size:1.05rem;'>"
                f"<span style='color:#059669;'>{p_counts['BUY']} Buy</span> • "
                f"<span style='color:#2563eb;'>{p_counts['HOLD']} Hold</span> • "
                f"<span style='color:#ff5252;'>{p_counts['SELL']} Sell</span></div>"
                f"<div style='font-size:0.74rem;color:#64748b;'>3-Yr Horizon: ROE + 200-SMA + Growth</div></div>",
                unsafe_allow_html=True,
            )

        st.markdown("<div style='height:10px;'></div>", unsafe_allow_html=True)

        filter_bucket = st.radio(
            "Filter Recommendations",
            ["All", "BUY", "HOLD", "SELL"],
            horizontal=True,
            key="stock_bucket_filter",
        )
        shown_stocks = [s for s in p_stocks if filter_bucket == "All" or s["bucket"] == filter_bucket]

        for st_item in shown_stocks:
            s_pnl_col = "#059669" if st_item["pnl"] >= 0 else "#ff5252"
            s_sign = "+" if st_item["pnl"] >= 0 else ""
            st.markdown(
                f"""
                <div class="strike-card" style="padding: 12px 16px; margin-bottom: 8px; border-left: 4px solid {st_item['color']};">
                    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 6px;">
                        <div>
                            <span style="font-size: 1.0rem; font-weight: 800; color: #0f172a;">{st_item['symbol']}</span>
                            <span style="font-size: 0.78rem; color: #64748b; margin-left: 8px;">Qty: {st_item['qty']} • Avg: ₹{st_item['avg_price']:,.2f} → LTP: ₹{st_item['ltp']:,.2f}</span>
                        </div>
                        <div style="display: flex; align-items: center; gap: 12px;">
                            <span style="font-size: 0.88rem; font-weight: 700; color: {s_pnl_col};">{s_sign}₹{st_item['pnl']:,.0f} ({s_sign}{st_item['pnl_pct']:.1f}%)</span>
                            <span style="font-size: 0.76rem; font-weight: 800; color: {st_item['color']}; background: #eef2f6; padding: 3px 10px; border-radius: 4px;">{st_item['action']}</span>
                        </div>
                    </div>
                    <div style="font-size: 0.78rem; color: #64748b; margin-bottom: 4px;">
                        <b>ROE:</b> {st_item.get('roe_pct', 0)}% | <b>P/E:</b> {st_item.get('pe', 0)} | <b>Rev Growth:</b> {st_item.get('rev_g', 0):+.1f}% | <b>Analyst Upside:</b> {st_item.get('upside_pct', 0):+.1f}% | <b>200-SMA:</b> ₹{st_item.get('sma200', st_item['sma50']):,.1f} | <b>RSI:</b> {st_item['rsi']} | <b>Score:</b> {st_item['score']}/100
                    </div>
                    <div style="font-size: 0.83rem; color: #334155; line-height: 1.4;">
                        {st_item['reason']}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )
    else:
        st.info(
            "No equity stocks synced yet. Click **🔄 Sync Kite Stocks Now** (after signing in with Zerodha above), "
            "upload your Kite Holdings CSV, or add a stock manually to see Buy / Hold / Sell analysis."
        )

    # --- SUBSECTION: FUNDAMENTAL & MACRO STOCK ADDITION SUGGESTIONS ---
    st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)
    st.markdown("**🌟 Top 3-Year Fundamental & Macro-Aligned Stocks to Add to Your Portfolio**")
    st.caption(
        "Long-term 3-year compounders screened using ROE, P/E, revenue growth, analyst target upside, RSI(14), "
        "and live Google Finance macro/news tailwinds (excluding stocks you already hold)."
    )

    held_syms = [h["symbol"] for h in holdings_list]
    top_picks = stock_analyzer.recommend_portfolio_additions(
        existing_symbols=held_syms, macro_data=macro_data, top_n=4
    )
    if top_picks:
        pk_cols = st.columns(2)
        for idx, pick in enumerate(top_picks):
            with pk_cols[idx % 2]:
                up_col = "#059669" if pick["upside_pct"] >= 10 else "#2563eb"
                st.markdown(
                    f"""
                    <div class="strike-card" style="padding: 12px 16px; margin-bottom: 10px; border-left: 4px solid {up_col};">
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
                            <div>
                                <span style="font-size: 1.0rem; font-weight: 800; color: #0f172a;">{pick['symbol']}</span>
                                <span style="font-size: 0.76rem; color: #64748b; margin-left: 6px;">{pick['sector']}</span>
                            </div>
                            <span style="font-size: 0.75rem; font-weight: 800; color: {up_col}; background: #eef2f6; padding: 2px 8px; border-radius: 4px;">
                                {pick['analyst_rating']} • Score {pick['score']}/100
                            </span>
                        </div>
                        <div style="font-size: 0.82rem; color: #334155; margin-bottom: 4px;">
                            <b>LTP:</b> ₹{pick['ltp']:,.2f} | <b>Analyst Upside:</b> <span style="color:{up_col}; font-weight:700;">{pick['upside_pct']:+.1f}%</span> | <b>ROE:</b> {pick['roe_pct']}% | <b>P/E:</b> {pick['pe']} | <b>RSI:</b> {pick['rsi']}
                        </div>
                        <div style="font-size: 0.8rem; color: #64748b; line-height: 1.4;">
                            <b>Catalyst:</b> {pick['macro_note']}
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                if st.button(f"➕ Add {pick['symbol']} (10 Qty) to Portfolio", key=f"add_pick_{pick['symbol']}", use_container_width=True):
                    cur_list = list(st.session_state["kite_holdings"])
                    cur_list.append({
                        "symbol": pick["symbol"],
                        "exchange": "NSE",
                        "qty": 10,
                        "avg_price": pick["ltp"] if pick["ltp"] > 0 else 1000.0,
                        "ltp": pick["ltp"] if pick["ltp"] > 0 else 1000.0,
                        "pnl": 0.0,
                        "day_chg_pct": 0.0,
                    })
                    st.session_state["kite_holdings"] = cur_list
                    stock_analyzer.save_holdings(cur_list)
                    st.rerun()

# Footer info
st.caption(
    "⚡ Built for active NIFTY 50 Option Traders. Real-time point weights, volume surges & heavyweight alignment. "
    "Designed to protect option sellers from gamma risk on trending breakout days."
)
