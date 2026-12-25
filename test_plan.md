# Test plan: Personal Finance Tracker

Prepared by Julius Ng with Claude. Written on 23 December 2026, before any trial was run. Not changed since.

## Approach

- Test both sides of every rule: a case it should apply to, and the closest case it should not.
- Work out expected values by hand from the input. Never copy them from the app's output.
- After anything is saved, check three things: what the user is told, what the screen shows, and what is still there after a reload.

## 1. Importing a statement

- A file with a purchase, a salary and a transfer: each row is stored once, with the right date, sign and amount.
- The same file again adds nothing. A file that overlaps an earlier one adds only the new rows.
- Rows that look alike but are separate transactions are all kept.
- Amounts: with cents, large, with a comma for thousands, zero, and blank in both columns.
- Dates: first and last day of a month, 29 February, a day above 12 and a day below 12.
- A row with an unreadable date or amount is left out, the other rows are stored, and the user is told which lines.
- Problem files: a missing column, columns in another order, headings only, empty, and not a bank statement at all. A rejected file changes nothing, and the user is told why.

## 2. Merchant names

- Every example in `ABOUT.md`.
- Lower case, extra spaces, and a description with nothing to remove.
- A shop with numbers or symbols in its own name keeps them, such as 7-ELEVEN or H&M.
- Two descriptions of one shop with different reference numbers give the same merchant.

## 3. Categories

- One example for each of the six rules, and every cash withdrawal code.
- Two-way codes with a positive and a negative amount.
- A transaction that fits two rules gets the earlier one.
- An unknown shop with an unknown code, and with no code at all.

## 4. Totals, filters and charts

- The top row matches totals worked out by hand from the sample file, to the cent.
- Months: one, several, all, and none selected.
- Categories: removing one lowers the spending views by exactly that category.
- Transfers and income: hidden at first, then each switched on alone, then both.
- Filters that leave nothing to show do not cause an error.
- All seven charts appear. Category amounts add up to the spending shown.
- After an upload, the totals and the month filter include the new data.

## 5. Transaction log

- Search by part of a merchant name, by text found only in the description, in different case, and with no match.
- The export holds exactly the rows on screen.
- Changing a category moves every transaction for that merchant, updates the totals and survives a reload.

## 6. Budgets

- Setting, changing and clearing a limit each survive a reload.
- Limits of zero, with cents, very large, and negative.
- Spending just under, exactly on and just over a limit.
- A budget with no spending, and spending with no budget.

## 7. Starting and using the app

- First start with no database: the sample data appears without errors.
- Starting again with an existing database changes nothing in it.
- The user is told when an upload, a category change or a budget has been saved.
