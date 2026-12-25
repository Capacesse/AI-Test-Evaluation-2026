"""
app.py — Entry Point
=====================
Orchestrates the modular dashboard components.
No business logic, no SQL, no chart construction lives here.

Run:
    streamlit run app.py
    streamlit run app.py -- --db path/to/finance.db
"""

import argparse
import pandas as pd
import streamlit as st

from core.bootstrap import ensure_database
from dashboard.charts import (
    build_budget_vs_actual_chart,
    build_category_bar,
    build_category_share_bar,
    build_cumulative_spend_chart,
    build_daily_spend_bar,
    build_income_vs_spend_bar,
    build_monthly_trend_bar,
    build_top_merchants_bar
)
from dashboard.data import (
    EXCLUDE_FROM_SPEND,
    add_missing_budget_rows,
    agg_by_category,
    agg_category_share,
    agg_cumulative_spend,
    agg_daily_spend,
    agg_monthly_trend,
    agg_top_merchants,
    get_expense_view,
    get_full_view,
    get_budget_variance,
    get_month_scoped,
    load_all_transactions,
    load_budgets,
    load_category_names,
    save_budgets
)
from dashboard.filters import render_sidebar
from dashboard.kpis import render_kpi_row
from dashboard.tables import render_transaction_log, render_uncategorised_review

# ── Page config ───────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="Personal Finance Tracker",
    page_icon="💳",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── DB path ───────────────────────────────────────────────────────────────────

def _db_path() -> str:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--db", default="finance.db")
    return p.parse_known_args()[0].db

DB_PATH = _db_path()

# ── 1. Load data ──────────────────────────────────────────────────────────────

# First run (fresh clone or cloud deployment): build a demo database from
# the bundled sample CSV so the dashboard is usable straight away.
ensure_database(DB_PATH)

df_all = load_all_transactions(DB_PATH)

if df_all.empty:
    st.error(
        f"The database at **{DB_PATH}** has no transactions. "
        "Run `python etl.py --reset` to rebuild it."
    )
    st.stop()

# ── 2. Sidebar → FilterState ──────────────────────────────────────────────────

state = render_sidebar(df_all, DB_PATH)

# ── 3. Derive filtered views ──────────────────────────────────────────────────

df_month_scope = get_month_scoped(df_all, state)  # KPIs & income chart
df_expenses    = get_expense_view(df_all, state)  # all spend charts
df_full        = get_full_view(df_all, state)     # transaction log

# ── 3.5 Load Budgets early so charts can use them ─────────────────────────────
all_cats = [c for c in df_all["category"].unique() if c not in EXCLUDE_FROM_SPEND]
df_budgets = add_missing_budget_rows(load_budgets(DB_PATH), all_cats)

# ── 4. Pre-aggregate once — reused by multiple charts ────────────────────────

cat_df   = agg_by_category(df_expenses)
share_df = agg_category_share(df_expenses)
trend_df = agg_monthly_trend(df_expenses)
daily_df = agg_daily_spend(df_expenses)
merch_df = agg_top_merchants(df_expenses)
cum_df = agg_cumulative_spend(df_expenses)
valid_cats = load_category_names(DB_PATH)

# ── 5. Render ─────────────────────────────────────────────────────────────────

st.title("💳 Personal Finance Tracker")

months_label = (
    ", ".join(state.selected_months)
    if len(state.selected_months) <= 3
    else f"{len(state.selected_months)} months selected"
)
st.caption(f"Showing {len(df_expenses):,} expense transactions · {months_label}")

render_kpi_row(df_month_scope, df_expenses)
st.markdown("---")

# Each chart has its own key. Without one, Streamlit builds an ID from the
# chart's content, and two charts that are both empty would clash and crash
# the page.

# ── Row 1 — Category breakdown + Budget vs Actual
r1_l, r1_r = st.columns(2)
with r1_l:
    st.plotly_chart(build_category_bar(cat_df), width="stretch", key="category_chart")
with r1_r:
    # Generate the variance dataframe
    months_shown = df_month_scope["month"].nunique()
    variance_df = get_budget_variance(df_expenses, df_budgets, months_shown)
    # Render the chart
    st.plotly_chart(
        build_budget_vs_actual_chart(variance_df, months_shown), width="stretch", key="budget_chart"
    )

st.markdown("---")

# Row 2 — Category share + income vs spend
r2_l, r2_r = st.columns(2)
with r2_l:
    st.plotly_chart(build_category_share_bar(share_df), width="stretch", key="share_chart")
with r2_r:
    st.plotly_chart(build_income_vs_spend_bar(df_month_scope), width="stretch", key="income_chart")

st.markdown("---")

# Row 3 — Daily spend + top merchants
r3_l, r3_r = st.columns(2)
with r3_l:
    st.plotly_chart(build_daily_spend_bar(daily_df), width="stretch", key="daily_chart")
with r3_r:
    st.plotly_chart(build_top_merchants_bar(merch_df), width="stretch", key="merchants_chart")

st.markdown("---")

# The container keeps this section's place on the page the same whether it
# shows a table or only a message. Otherwise the open log below would close
# when the last merchant is categorised, hiding the "saved" message.
with st.container():
    render_uncategorised_review(df_all)
st.markdown("---")
render_transaction_log(df_full, valid_cats, DB_PATH)
st.markdown("---")

# ── Row 4 — Cumulative Spend Curve
st.plotly_chart(build_cumulative_spend_chart(cum_df), width="stretch", key="cumulative_chart")

# ── Interactive Budget Editor ─────────────────────────────────────────────────
st.subheader("🎯 Monthly Budget Targets")

edited_budgets = st.data_editor(
    df_budgets,
    width="stretch",
    num_rows="dynamic", # Lets you add or delete rows
    column_config={
        "category": st.column_config.TextColumn("Category", disabled=True),
        "monthly_limit": st.column_config.NumberColumn(
            "Monthly Limit (SGD)", 
            min_value=0.0, 
            format="$ %.2f"
        )
    },
    hide_index=True,
    key="budget_editor"
)

if st.button("Save Budget Limits", type="primary"):
    save_budgets(DB_PATH, edited_budgets)
    # The page reruns straight after saving, which would wipe a message shown
    # here. Store it and show it on the next run instead.
    st.session_state["budgets_saved"] = True
    st.rerun()

if st.session_state.pop("budgets_saved", False):
    st.success("✅ Budgets successfully updated!")