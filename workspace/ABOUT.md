# Personal Finance Tracker

A dashboard for DBS/POSB bank statements. It reads a CSV export, cleans it, sorts each transaction into a category, stores it in SQLite and shows it in Streamlit.

## Importing a statement

- A DBS/POSB export has the columns Transaction Date, Description, Withdrawal Amount, Deposit Amount and Transaction Code.
- Dates are written day first, such as 05/01/2025, or year first, such as 2025-01-05 or 2025/01/05.
- Withdrawals become negative amounts and deposits become positive ones. Rows with no amount are dropped.
- Amounts may use commas for thousands, such as 1,234.50.
- A row whose date or amount cannot be read is left out, and the user is told which lines. The other rows are imported.
- Importing the same file again does not add anything.
- A file that is not a supported bank statement, or has no transactions in it, is rejected, and the user is told why.

## Cleaning merchant names

Card and reference numbers are removed from the bank's description:

| Bank description | Merchant |
| --- | --- |
| `GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000` | `GRAB` |
| `GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000` | `YOUTUBE PREMIUM` |
| `FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000` | `FOOD PANDA` |

## Categories

Each transaction gets a category from the first rule that applies:

1. Cash withdrawal codes (`AWL`, `WDL`, `ATM`) are Cash Withdrawals.
2. Codes used in both directions depend on the sign of each transaction. `ICT` is Income when positive and PayNow & FAST when negative.
3. Some codes decide the category alone. `AIA` is Insurance.
4. A known merchant name decides it. "spotify" is Subscriptions.
5. A general code is the fallback. `POS` at an unknown merchant is Shopping.
6. Anything else is Uncategorised.

## The dashboard

- The top row shows Total Spent, Total Income, Net Flow and Unique Merchants for the selected months.
- The sidebar uploads a statement and filters by month and category. Transfers and income are hidden from the spending views unless switched on.
- Seven charts show spending by category, day, month and merchant.
- The transaction log can be searched by merchant or description, exported to CSV, and used to change a merchant's category. The search ignores case and matches the text as typed.
- The budget table stores a monthly limit for each spending category. One chart compares spending with that limit, multiplied by the number of months shown.
- The user is told when an upload, a category change or a budget has been saved.
- If there is no database yet, the app creates one from `bank_export_sample.csv`.
