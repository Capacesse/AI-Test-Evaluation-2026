"""
core/transformer.py
===================
Extract and Transform steps.
Accepts a file path (str) or any file-like object (BytesIO from Streamlit).
"""

import hashlib
import logging
import re
from io import BytesIO, StringIO
from pathlib import Path
from typing import Union

import pandas as pd

log = logging.getLogger(__name__)

# Merchant name cleaning
_NOISE_TOKENS = [
    " SINGAPORE", " PTE LTD", " SDN BHD", " LTD", " (S)",
    " PVT", " PRIVATE", " HOLDINGS", " INTERNATIONAL", " GROUP",
]

# Strips trailing reference codes: GRAB*00123456, NETS#REF991, etc.
_REF_SUFFIX   = re.compile(r'[*#]\S*')
# Strips leading reference codes that DBS sometimes prepends: "00123 MERCHANT"
_REF_PREFIX   = re.compile(r'^\d{5,}\s+')
# Collapse runs of whitespace
_WHITESPACE   = re.compile(r'\s{2,}')

# Merchant name normalisation map — applied AFTER basic cleaning.
# Maps normalised substrings → canonical display names.
# Extend this as you find variants in your own exports.
MERCHANT_ALIASES: dict[str, str] = {
    "GRAB FOOD":    "GRAB FOOD",
    "GRAB*FOOD":    "GRAB FOOD",
    "GRABFOOD":     "GRAB FOOD",
    "GRAB CAR":     "GRAB TRANSPORT",
    "GRAB TAXI":    "GRAB TRANSPORT",
    "GRAB RIDE":    "GRAB TRANSPORT",
    "MCDONALDS":    "MCDONALD'S",
    "MCDONALD S":   "MCDONALD'S",
    "COMFORTDELGRO":"COMFORT DELGRO",
    "COMFORT TAXI": "COMFORT DELGRO",
    "CDG TAXI":     "COMFORT DELGRO",
    "SP SERVICES":  "SINGAPORE POWER",
    "SP GROUP":     "SINGAPORE POWER",
    "NTUC FAIRPRICE":"FAIRPRICE",
    "FAIRPRICE XTRA":"FAIRPRICE",
    "FAIRPRICE FINEST":"FAIRPRICE",
    "APPLE COM BILL":"APPLE.COM",
    "APPLE.COM/BILL":"APPLE.COM",
    "AMZNPRIME":    "AMAZON PRIME",
}

# ── Bank-Specific Column Mappings ─────────────────────────────────────────────
# Maps the specific bank's column headers to our internal standard names.
# WIP: Expand OCBC and UOB when sample files are obtained.

DBS_MAPPING = {
    "Transaction Date":  "transaction_date",
    "Description":       "description",
    "Withdrawal Amount": "withdrawal",
    "Deposit Amount":    "deposit",
    "Transaction Code":  "transaction_code",
}

# TODO: Update these exact strings when you get a sample OCBC/UOB file
OCBC_MAPPING = {
    "Description":      "description",
    "Transaction Date": "transaction_date", 
    "Withdrawals":      "withdrawal", # Guessed header
    "Deposits":         "deposit",    # Guessed header
}

UOB_MAPPING = {
    "Transaction Date": "transaction_date",
    "Transaction Desc": "description", # Guessed header
    "Withdrawal":       "withdrawal",  # Guessed header
    "Deposit":          "deposit",     # Guessed header
}


def extract(source: Union[str, BytesIO]) -> pd.DataFrame:
    """
    Read the raw bank CSV.
    source = file path string or BytesIO / Streamlit UploadedFile.

    The index holds each row's line number in the file, so that a row that
    cannot be read can be pointed out to the user.
    """
    raw = source.read() if hasattr(source, "read") else Path(source).read_bytes()
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw

    # A file may start with empty lines, so find the line the heading is on.
    body = text.lstrip()
    heading_line = text[: len(text) - len(body)].count("\n") + 1

    # Empty lines are kept for now, or the line numbers would be wrong.
    df = pd.read_csv(StringIO(body), dtype=str, keep_default_na=False, skip_blank_lines=False)
    if len(df) and not isinstance(df.index, pd.RangeIndex):
        raise ValueError("The rows have more columns than the heading.")
    df.index = range(heading_line + 1, heading_line + 1 + len(df))

    log.info("Loaded %d raw rows.", len(df))
    return df


def transform(df: pd.DataFrame) -> pd.DataFrame:
    """
    Clean and normalise the raw DataFrame.

    Output columns:
        transaction_date   ISO-8601 'YYYY-MM-DD'
        year_month         'YYYY-MM' for grouping
        amount             signed float (negative = expense)
        description        normalised uppercase string (original, for audit)
        transaction_code   normalised uppercase code or None
        merchant_name      deduplicated canonical merchant name
        transaction_hash   SHA-256 of (date|amount|description|occurrence) — dedup key

    Rows whose date or amount cannot be read are left out. Their line numbers
    are returned in .attrs["left_out"] so the caller can tell the user.
    """
    log.info("Transforming %d rows…", len(df))

    # ── Multi-Bank Fingerprinting & Renaming ──────────────────────────────────
    columns = set(df.columns)
    
    if "Transaction Code" in columns and "Withdrawal Amount" in columns:
        log.info("Detected DBS/POSB statement format.")
        rename_map = DBS_MAPPING
    elif "Withdrawals" in columns: # Replace with actual OCBC unique column
        log.info("Detected OCBC statement format.")
        rename_map = OCBC_MAPPING
    elif "Transaction Desc" in columns: # Replace with actual UOB unique column
        log.info("Detected UOB statement format.")
        rename_map = UOB_MAPPING
    else:
        # If it doesn't match any known bank, raise a clear error that the 
        # Streamlit UI can catch and display gracefully.
        raise ValueError("Unsupported CSV format. Ensure it is a valid DBS, OCBC, or UOB statement.")

    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})

    # Ignore lines with nothing in them. Some exports end with ",,,,".
    df = df.fillna("").map(str.strip)
    df = df[(df != "").any(axis=1)].copy()

    # Ensure required columns exist after renaming
    required_cols = {"transaction_date", "description", "withdrawal", "deposit"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(f"Missing required columns after bank mapping: {missing}")

    # ── Transaction code ──────────────────────────────────────────────────────
    if "transaction_code" not in df.columns:
        df["transaction_code"] = None
    else:
        df["transaction_code"] = (
            df["transaction_code"].str.strip().str.upper().replace("", None)
        )

    # ── Dates and amounts ─────────────────────────────────────────────────────
    df["transaction_date"] = _parse_dates(df["transaction_date"])
    df["withdrawal"] = _parse_amounts(df["withdrawal"])
    df["deposit"] = _parse_amounts(df["deposit"])

    # A row that cannot be read is left out, but never silently.
    unreadable = df[["transaction_date", "withdrawal", "deposit"]].isna().any(axis=1)
    left_out = df.index[unreadable].tolist()  # line numbers, see extract()
    if left_out:
        log.warning("Date or amount could not be read on %s.", describe_lines(left_out))
    df = df[~unreadable].copy()

    df["year_month"] = df["transaction_date"].dt.strftime("%Y-%m")
    df["transaction_date"] = df["transaction_date"].dt.strftime("%Y-%m-%d")

    df["amount"] = df["deposit"] - df["withdrawal"]

    # ── Descriptions ─────────────────────────────────────────────────────────
    df["description"] = (
        df["description"].str.strip().str.upper().replace("", "UNKNOWN PAYEE")
    )

    # ── Drop zero-amount rows ─────────────────────────────────────────────────
    before = len(df)
    df     = df[df["amount"] != 0].copy()
    log.info("Dropped %d zero-amount rows. %d remain.", before - len(df), len(df))

    if df.empty:
        message = "This file has no transactions to import."
        if left_out:
            message += f" The date or amount could not be read on {describe_lines(left_out)}."
        raise ValueError(message)

    # ── Merchant names (after zeroes dropped) ────────────────────────────────
    df["merchant_name"] = df["description"].apply(_normalise_merchant)

    # ── Deduplication hash ────────────────────────────────────────────────────
    # Hash is computed on the raw description (not the cleaned merchant name)
    # so it's stable even if normalisation logic changes in future.
    #
    # Two genuine purchases can share a date, amount and description (two
    # SGD 1.09 bus rides in one day). To keep both, each repeat within the
    # file gets an occurrence number (0, 1, 2…) that is part of its hash.
    # Re-importing the same file numbers the rows the same way, so the
    # hashes match and nothing is inserted twice.
    df["_occurrence"] = df.groupby(
        ["transaction_date", "amount", "description"]
    ).cumcount()

    repeats = int((df["_occurrence"] > 0).sum())
    if repeats:
        log.info(
            "%d row(s) repeat an earlier date, amount and description in this "
            "file. They are kept as separate transactions.",
            repeats,
        )

    df["transaction_hash"] = df.apply(
        lambda r: _compute_hash(
            r["transaction_date"], r["amount"], r["description"], r["_occurrence"]
        ),
        axis=1,
    )

    result = df[[
        "transaction_date", "year_month", "amount",
        "description", "transaction_code", "merchant_name", "transaction_hash",
    ]]
    result.attrs["left_out"] = left_out
    return result


def describe_lines(lines: list[int]) -> str:
    """[3] -> 'line 3', [3, 4] -> 'lines 3 and 4'. Long lists are shortened."""
    if len(lines) == 1:
        return f"line {lines[0]}"
    if len(lines) > 6:
        return f"lines {', '.join(map(str, lines[:5]))} and {len(lines) - 5} more"
    return f"lines {', '.join(map(str, lines[:-1]))} and {lines[-1]}"


# A date that starts with the year is always year, month, day:
# 2025-01-02, 2025/1/2, 2025.01.02 or 20250102.
_YEAR_FIRST = re.compile(r"^\d{4}([-/.])\d{1,2}\1\d{1,2}(?!\d)|^\d{8}$")


def _parse_dates(raw: pd.Series) -> pd.Series:
    """
    Parse bank statement dates.

    A date that starts with the year is unambiguous and is parsed as written.
    Everything else is treated as day-first (02/01/2025 = 2 January), which
    is how Singapore banks write dates.

    The two cases must be handled separately: applying dayfirst=True to a
    year-first date makes pandas read 2025-01-02 as 1 February.
    """
    raw = raw.astype(str).str.strip()
    year_first = raw.str.match(_YEAR_FIRST)

    parsed = pd.Series(pd.NaT, index=raw.index, dtype="datetime64[ns]")
    parts = raw[year_first].str.extract(r"^(\d{4})\D?(\d{1,2})\D?(\d{1,2})")
    parsed[year_first] = pd.to_datetime(
        parts[0] + "-" + parts[1].str.zfill(2) + "-" + parts[2].str.zfill(2),
        format="%Y-%m-%d",
        errors="coerce",
    )
    parsed[~year_first] = pd.to_datetime(
        raw[~year_first], format="mixed", dayfirst=True, errors="coerce"
    )
    return parsed


# 1,234.50 but not 12,50: a comma is only removed where it marks thousands.
_THOUSANDS = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$")


def _parse_amounts(raw: pd.Series) -> pd.Series:
    """
    Read amounts such as 45.30 or 1,234.50.

    A blank cell means no money moved in that column, so it becomes 0. Any
    other text becomes NaN, so that the row can be reported. Reading it as 0
    would drop the row without anyone noticing.
    """
    text = raw.mask(raw.str.match(_THOUSANDS), raw.str.replace(",", ""))
    return pd.to_numeric(text, errors="coerce").mask(raw == "", 0.0)


def _compute_hash(
    date: str, amount: float, description: str, occurrence: int = 0
) -> str:
    """
    Deterministic SHA-256 hash identifying one bank transaction.
    Truncated to 16 hex chars (64 bits), more than sufficient for personal
    transaction volumes.

    occurrence is 0 for the first row with a given date, amount and
    description, 1 for the second identical row, and so on. The first
    occurrence is hashed without the number, so hashes stored by earlier
    versions of this project still match.
    """
    raw = f"{date}|{amount:.2f}|{description}"
    if occurrence:
        raw += f"|{int(occurrence)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _normalise_merchant(description: str) -> str:
    """
    Produce a clean, canonical merchant name from a raw bank description.
    Includes aggressive stripping for DBS terminal noise.
    """
    # Force uppercase immediately for consistent regex matching
    name = description.upper()

    # 1. Strip the standard DBS card terminal suffix (e.g., " SI SGP 02JAN 5264...")
    name = re.sub(r'\s+(SI )?SGP\s+\d{2}[A-Z]{3}.*$', '', name)

    # 2. Strip Grab/FoodPanda/Google reference codes and prefixes.
    #    A Grab reference always contains a digit, so a word such as FOOD is kept.
    name = name.replace('GRAB*FOOD', 'GRAB FOOD')
    name = re.sub(r'^GRAB\*\s*(GPC-\S+|(?=\S*\d)[A-Z0-9-]+)', 'GRAB ', name)
    name = name.replace('FP*FOOD PANDA', 'FOOD PANDA')
    name = name.replace('GOOGLE*YOUTUBEPREMIUM', 'YOUTUBE PREMIUM')
    name = re.sub(r'\s+SG\s*$', '', name)

    # Strip a trailing lone initial left behind by the terminal suffix,
    # e.g. "YOUTUBE PREMIUM G." -> "YOUTUBE PREMIUM"
    name = re.sub(r'\s+[A-Z]\.\s*$', '', name)

    # 3. Existing logic: Leading digits & Trailing reference codes
    name = _REF_PREFIX.sub("", name)
    name = _REF_SUFFIX.sub("", name)

    # 4. Existing logic: Noise tokens
    for token in _NOISE_TOKENS:
        name = name.replace(token, "")

    # 5. Existing logic: Whitespace + length cap
    name = _WHITESPACE.sub(" ", name).strip()[:45]

    # 6. Existing logic: Alias resolution
    for alias, canonical in MERCHANT_ALIASES.items():
        if alias in name:
            return canonical

    return name
