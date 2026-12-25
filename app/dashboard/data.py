"""
dashboard/data.py
=================
All data access for the dashboard.  No Streamlit UI code lives here —
only queries, caching, and DataFrame transformations.

Design rules:
  • Every public function is decorated with @st.cache_data so results
    are reused across reruns unless the inputs change.
  • All DB connections are opened and closed within the function —
    never leak a connection into the caller.
  • Filter logic lives here so charts and KPIs all work from the
    same filtered DataFrames, never filtering independently.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import streamlit as st

from core.categoriser import BIDIRECTIONAL_CODES

# ── Categories that distort pure "spending" views ─────────────────────────────
EXCLUDE_FROM_SPEND: list[str] = [
    "Income",
    "Transfers",
    "PayNow & FAST",
    "Cash Withdrawals",
    "Internal Transfers",
]


# ── Filter state ──────────────────────────────────────────────────────────────

@dataclass
class FilterState:
    """
    Single object carrying every active filter.
    Passed from the sidebar renderer into every chart / table function,
    so there is no implicit global state.
    """
    selected_months:     list[str]
    selected_categories: list[str]
    show_transfers:      bool
    show_income:         bool


# ── Raw data loaders ──────────────────────────────────────────────────────────

@st.cache_data(ttl=60, show_spinner=False)
def load_all_transactions(db_path: str) -> pd.DataFrame:
    """
    Load the full v_transactions_full view into a DataFrame.
    Cached for 60 seconds — stale after an ETL re-run until refresh.

    Extra columns added here:
      month      — 'YYYY-MM' period string for grouping
      day        — integer day-of-month for daily charts
      is_expense — boolean convenience flag
    """
    if not Path(db_path).exists():
        return pd.DataFrame()

    conn = sqlite3.connect(db_path)
    df = pd.read_sql_query(
        """
        SELECT t.transaction_id,
               t.transaction_date,
               t.amount,
               t.description,
               t.transaction_code,
               tc.description  AS code_description,
               m.name          AS merchant,
               c.name          AS category
        FROM   Transactions   t
        JOIN   Merchants      m  ON t.merchant_id      = m.merchant_id
        JOIN   Categories     c  ON m.category_id      = c.category_id
        LEFT JOIN TransactionCodes tc ON t.transaction_code = tc.code
        ORDER  BY t.transaction_date DESC
        """,
        conn,
        parse_dates=["transaction_date"],
    )
    conn.close()

    # A category belongs to a merchant, but a person can both pay you and be
    # paid by you. For two-way codes the direction of each transaction decides.
    # A category the user chose for the merchant is left alone.
    two_way = df["transaction_code"].isin(BIDIRECTIONAL_CODES) & df["category"].isin(
        ["Income", "PayNow & FAST"]
    )
    df.loc[two_way & (df["amount"] > 0), "category"] = "Income"
    df.loc[two_way & (df["amount"] < 0), "category"] = "PayNow & FAST"

    df["month"]      = df["transaction_date"].dt.to_period("M").astype(str)
    df["day"]        = df["transaction_date"].dt.day
    df["is_expense"] = df["amount"] < 0
    return df


@st.cache_data(ttl=300, show_spinner=False)
def load_category_names(db_path: str) -> list[str]:
    """
    All category names from the DB, sorted alphabetically.
    """
    if not Path(db_path).exists():
        return []
    conn = sqlite3.connect(db_path)
    names = pd.read_sql_query(
        "SELECT name FROM Categories ORDER BY name", conn
    )["name"].tolist()
    conn.close()
    return names


# ── Filtered views ────────────────────────────────────────────────────────────

def get_month_scoped(df: pd.DataFrame, state: FilterState) -> pd.DataFrame:
    """
    Filter to selected months only — used for KPIs so that Income and
    Net Flow are never affected by the category or transfer toggles.
    """
    if state.selected_months:
        return df[df["month"].isin(state.selected_months)].copy()
    return df.copy()


def get_expense_view(df: pd.DataFrame, state: FilterState) -> pd.DataFrame:
    """
    The primary spending DataFrame used by most charts.
    Applies: month filter → category filter → expense-only → transfer toggle.
    """
    result = df.copy()

    if state.selected_months:
        result = result[result["month"].isin(state.selected_months)]

    if state.selected_categories:
        result = result[result["category"].isin(state.selected_categories)]

    # Always start with expenses only for spend charts
    result = result[result["amount"] < 0]

    # Optionally suppress transfer-type categories
    if not state.show_transfers:
        result = result[~result["category"].isin([
            "Transfers", "PayNow & FAST",
            "Cash Withdrawals", "Internal Transfers",
        ])]

    return result.copy()


def get_full_view(df: pd.DataFrame, state: FilterState) -> pd.DataFrame:
    """
    Month + category filtered view including both income and expenses.
    Used by the transaction log.
    """
    result = df.copy()
    if state.selected_months:
        result = result[result["month"].isin(state.selected_months)]
    if state.selected_categories:
        result = result[result["category"].isin(state.selected_categories)]
    if not state.show_income:
        result = result[result["amount"] < 0]
    return result.copy()


# ── Aggregations (pre-computed here so charts stay thin) ─────────────────────

def agg_by_category(df_expenses: pd.DataFrame) -> pd.DataFrame:
    """
    Total absolute spend per category, sorted descending.
    """
    return (
        df_expenses
        .groupby("category")["amount"]
        .sum().abs()
        .reset_index()
        .rename(columns={"amount": "spent"})
        .sort_values("spent", ascending=False)
    )


def agg_monthly_trend(df_expenses: pd.DataFrame) -> pd.DataFrame:
    """
    Total spend per (month, category) pair.
    """
    return (
        df_expenses
        .groupby(["month", "category"])["amount"]
        .sum().abs()
        .reset_index()
        .rename(columns={"amount": "spent"})
    )


def agg_daily_spend(df_expenses: pd.DataFrame) -> pd.DataFrame:
    """
    Total spend per (day, category) within the filtered window.
    """
    return (
        df_expenses
        .groupby(["day", "category"])["amount"]
        .sum().abs()
        .reset_index()
        .rename(columns={"amount": "spent"})
    )


def agg_top_merchants(df_expenses: pd.DataFrame, n: int = 12) -> pd.DataFrame:
    """
    Top N merchants by total absolute spend.
    """
    return (
        df_expenses
        .groupby(["merchant", "category"])["amount"]
        .agg(total="sum", txns="count")
        .reset_index()
        .assign(total=lambda x: x["total"].abs())
        .sort_values("total", ascending=False)
        .head(n)
    )


def agg_category_share(df_expenses: pd.DataFrame) -> pd.DataFrame:
    """
    Category spend as a percentage of total — used for the share bar chart
    (replaces pie chart).
    """
    cat_df = agg_by_category(df_expenses)
    total  = cat_df["spent"].sum()
    if total == 0:
        cat_df["share_pct"] = 0.0
    else:
        cat_df["share_pct"] = (cat_df["spent"] / total * 100).round(1)
    return cat_df


def load_budgets(db_path: str) -> pd.DataFrame:
    """
    Loads the user's defined budget limits.
    """
    if not Path(db_path).exists():
        return pd.DataFrame(columns=["category", "monthly_limit"])
        
    conn = sqlite3.connect(db_path)
    try:
        df = pd.read_sql_query("SELECT category, monthly_limit FROM Budgets", conn)
    except pd.errors.DatabaseError:
        df = pd.DataFrame(columns=["category", "monthly_limit"])
    finally:
        conn.close()
        
    return df


def add_missing_budget_rows(df_budgets: pd.DataFrame, categories: list[str]) -> pd.DataFrame:
    """
    Give every category a row, with a limit of 0 if none has been saved.

    Without this, a category that first appears after budgets were saved would
    never get a row, and the user could not set a limit for it.
    """
    saved = set(df_budgets["category"])
    rows = df_budgets[["category", "monthly_limit"]].to_dict("records")
    rows += [{"category": c, "monthly_limit": 0.0} for c in categories if c not in saved]
    return pd.DataFrame(rows, columns=["category", "monthly_limit"]).astype(
        {"category": "str", "monthly_limit": "float64"}
    )


def save_budgets(db_path: str, df_budgets: pd.DataFrame) -> None:
    """
    Overwrites the Budgets table with updated limits from the UI.
    """
    conn = sqlite3.connect(db_path)
    # Replace the whole table with the new limits
    df_budgets.to_sql("Budgets", conn, if_exists="replace", index=False)
    conn.commit()
    conn.close()
    # Clear the Streamlit cache so the dashboard immediately reflects the new limits
    st.cache_data.clear()


def get_budget_variance(
    df_expenses: pd.DataFrame, df_budgets: pd.DataFrame, months: int = 1
) -> pd.DataFrame:
    """
    Merges actual spend with budget limits for comparison.

    Limits are per month, so they are multiplied by the number of months that
    df_expenses covers.
    """
    df_budgets = df_budgets.assign(monthly_limit=df_budgets["monthly_limit"] * months)

    # Get current spend per category
    cat_df = agg_by_category(df_expenses)
    
    # Merge with budget limits (Outer join so we see budgets even if spend is 0)
    merged = pd.merge(
        df_budgets, 
        cat_df, 
        on="category", 
        how="outer"
    ).fillna(0) # Replace NaN with 0
    
    # Filter out categories that have neither a budget nor any spend
    merged = merged[(merged["monthly_limit"] > 0) | (merged["spent"] > 0)].copy()
    
    # Calculate variance (how much budget is left)
    merged["remaining"] = merged["monthly_limit"] - merged["spent"]
    merged["utilisation_pct"] = (merged["spent"] / merged["monthly_limit"].replace(0, 1)) * 100
    
    # Sort by utilisation so the most "in danger" categories appear first
    return merged.sort_values("utilisation_pct", ascending=False)


def agg_cumulative_spend(df_expenses: pd.DataFrame) -> pd.DataFrame:
    """
    Calculates the cumulative sum of expenses over time.
    """
    if df_expenses.empty:
        return pd.DataFrame()
        
    # Group by exact date to get the daily total
    daily = (
        df_expenses
        .groupby("transaction_date")["amount"]
        .sum().abs()
        .reset_index()
        .sort_values("transaction_date")
    )
    
    # Calculate the running total
    daily["cumulative_spend"] = daily["amount"].cumsum()
    return daily


def update_merchant_category(db_path: str, merchant_name: str, new_category_name: str) -> None:
    """
    Updates the category for a specific merchant directly in the database.
    """
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    # Look up category_id for new category
    cursor.execute("SELECT category_id FROM Categories WHERE name = ?", (new_category_name,))
    cat_result = cursor.fetchone()
    
    if cat_result:
        new_cat_id = cat_result[0]
        # Update merchant's linked category
        cursor.execute(
            "UPDATE Merchants SET category_id = ? WHERE name = ?",
            (new_cat_id, merchant_name)
        )
        conn.commit()
        
    conn.close()
    
    # Clear StreamLit cached data so the dashboard instantly reflects the change
    st.cache_data.clear()