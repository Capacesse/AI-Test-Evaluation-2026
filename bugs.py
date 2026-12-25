"""
The real bugs from the Personal Finance Tracker.

KNOWN_BUGS are defects 1 to 8 in its log. They were known when the test plan
was drafted. LATER_BUGS are defects 12 to 20, which were found afterwards.

Each one is stored as small text edits: (file, correct code, buggy code).
Applying the edits to a copy of app/ puts that one bug back and changes
nothing else. The buggy code is taken from the project's own Git history.
"""

KNOWN_BUGS = [
    {
        "id": "K1",
        "title": "ISO dates are read day-first, so 2025-01-02 becomes 1 February",
        "edits": [(
            "core/transformer.py",
            '    df["transaction_date"] = _parse_dates(df["transaction_date"])\n',
            '    df["transaction_date"] = pd.to_datetime(\n'
            '        df["transaction_date"],\n'
            '        format="mixed",\n'
            '        dayfirst=True,\n'
            '        errors="coerce",\n'
            '    )\n',
        )],
    },
    {
        "id": "K2",
        "title": "The error for a rejected upload disappears, replaced by a success message",
        "edits": [(
            "dashboard/filters.py",
            '                        st.error(f"Error parsing the CSV file: {e}")\n',
            '                        st.error(f"Error parsing the CSV file: {e}")\n'
            '                        st.cache_data.clear()\n'
            '                        st.success("✅ Database updated successfully.")\n'
            '                        st.rerun()\n',
        )],
    },
    {
        "id": "K3",
        "title": "The dashboard does not show new transactions after a successful upload",
        "edits": [(
            "dashboard/filters.py",
            '                    st.session_state["upload_result"] = (\n'
            '                        f"✅ Processed successfully! {inserted} new transactions "\n'
            '                        f"added. ({skipped} duplicates skipped)."\n'
            '                    )\n'
            '                    if left_out:\n'
            '                        st.session_state["upload_warning"] = (\n'
            '                            f"⚠️ {len(left_out)} row(s) left out. The date or amount "\n'
            '                            f"could not be read on {describe_lines(left_out)}. Fix "\n'
            '                            "them and upload the file again. Rows already added will "\n'
            '                            "be skipped."\n'
            '                        )\n'
            '                    # Clear the cache so the dashboard reads the new rows, then\n'
            '                    # redraw. Only on success: an error message must stay visible.\n'
            '                    st.cache_data.clear()\n'
            '                    st.rerun()\n',
            '                    st.success(\n'
            '                        f"✅ Processed successfully! {inserted} new transactions "\n'
            '                        f"added. ({skipped} duplicates skipped)."\n'
            '                    )\n'
            '                    if left_out:\n'
            '                        st.warning(\n'
            '                            f"⚠️ {len(left_out)} row(s) left out. The date or amount "\n'
            '                            f"could not be read on {describe_lines(left_out)}. Fix "\n'
            '                            "them and upload the file again. Rows already added will "\n'
            '                            "be skipped."\n'
            '                        )\n',
        )],
    },
    {
        "id": "K4",
        "title": "The uploaded bank statement is left on disk in plain text",
        "edits": [(
            "dashboard/filters.py",
            '    clean_df = transform(extract(uploaded_file))\n',
            '    temp_path = "temp_upload.csv"\n'
            '    content = uploaded_file.read()\n'
            '    with open(temp_path, "wb") as f:\n'
            '        f.write(content if isinstance(content, bytes) else content.encode())\n'
            '    try:\n'
            '        clean_df = transform(extract(temp_path))\n'
            '    except Exception:\n'
            '        import os\n'
            '        os.remove(temp_path)\n'
            '        raise\n',
        )],
    },
    {
        "id": "K5",
        "title": "Two identical purchases on one day are stored as one",
        "edits": [
            (
                "core/transformer.py",
                '            r["transaction_date"], r["amount"], r["description"], r["_occurrence"]\n'
                '        ),\n'
                '        axis=1,\n'
                '    )\n',
                '            r["transaction_date"], r["amount"], r["description"]\n'
                '        ),\n'
                '        axis=1,\n'
                '    )\n'
                '    df = df.drop_duplicates(subset="transaction_hash")\n',
            ),
        ],
    },
    {
        "id": "K6",
        "title": "The app cannot be used on first run, when there is no database yet",
        "edits": [("app.py", "\nensure_database(DB_PATH)\n", "\n")],
    },
    {
        "id": "K7",
        "title": "The confirmation after saving a budget vanishes almost at once",
        "edits": [
            (
                "app.py",
                '    st.session_state["budgets_saved"] = True\n    st.rerun()\n',
                '    st.success("✅ Budgets successfully updated!")\n    st.rerun()\n',
            ),
            (
                "app.py",
                '\nif st.session_state.pop("budgets_saved", False):\n'
                '    st.success("✅ Budgets successfully updated!")',
                '',
            ),
        ],
    },
    {
        "id": "K8",
        "title": "A second visitor during first start gets a crash or an empty dashboard",
        "edits": [
            ("core/bootstrap.py", "    with _BUILD_LOCK:\n", "    with threading.Lock():\n"),
            (
                "core/bootstrap.py",
                '        building = target.with_name(f"{target.stem}.building.db")\n'
                '        building.unlink(missing_ok=True)  # left behind if a build was killed\n',
                '        building = target\n',
            ),
            ("core/bootstrap.py", "        building.replace(target)\n", ""),
        ],
    },
]

LATER_BUGS = [
    {
        "id": "L1",
        "title": "The page crashes when the selection has no spending, such as only Income",
        "edits": [
            ("app.py", '    st.plotly_chart(build_category_bar(cat_df), width="stretch", key="category_chart")\n',
             '    st.plotly_chart(build_category_bar(cat_df), width="stretch")\n'),
            ("app.py", '    st.plotly_chart(build_category_share_bar(share_df), width="stretch", key="share_chart")\n',
             '    st.plotly_chart(build_category_share_bar(share_df), width="stretch")\n'),
            ("app.py", '    st.plotly_chart(build_income_vs_spend_bar(df_month_scope), width="stretch", key="income_chart")\n',
             '    st.plotly_chart(build_income_vs_spend_bar(df_month_scope), width="stretch")\n'),
            ("app.py", '    st.plotly_chart(build_daily_spend_bar(daily_df), width="stretch", key="daily_chart")\n',
             '    st.plotly_chart(build_daily_spend_bar(daily_df), width="stretch")\n'),
            ("app.py", '    st.plotly_chart(build_top_merchants_bar(merch_df), width="stretch", key="merchants_chart")\n',
             '    st.plotly_chart(build_top_merchants_bar(merch_df), width="stretch")\n'),
            ("app.py", 'st.plotly_chart(build_cumulative_spend_chart(cum_df), width="stretch", key="cumulative_chart")\n',
             'st.plotly_chart(build_cumulative_spend_chart(cum_df), width="stretch")\n'),
            ("app.py", 'width="stretch", key="budget_chart"\n', 'width="stretch"\n'),
        ],
    },
    {
        "id": "L2",
        "title": "The log search reads its text as a pattern, so ( crashes the page",
        "edits": [
            ("dashboard/tables.py",
             'display["merchant"].str.contains(search, case=False, na=False, regex=False)',
             'display["merchant"].str.contains(search, case=False, na=False)'),
            ("dashboard/tables.py",
             'display["description"].str.contains(search, case=False, na=False, regex=False)',
             'display["description"].str.contains(search, case=False, na=False)'),
        ],
    },
    {
        "id": "L3",
        "title": "A category that appears after budgets were saved never gets a budget row",
        "edits": [(
            "app.py",
            "df_budgets = add_missing_budget_rows(load_budgets(DB_PATH), all_cats)\n",
            "df_budgets = load_budgets(DB_PATH)\n"
            "if df_budgets.empty:\n"
            "    df_budgets = add_missing_budget_rows(df_budgets, all_cats)\n",
        )],
    },
    {
        "id": "L4",
        "title": "Categorising the last uncategorised merchant closes the log and hides the confirmation",
        "edits": [(
            "app.py",
            "with st.container():\n    render_uncategorised_review(df_all)\n",
            "render_uncategorised_review(df_all)\n",
        )],
    },
    {
        "id": "L5",
        "title": "Dates such as 2025/01/05 are read as 1 May",
        "edits": [(
            "core/transformer.py",
            '_YEAR_FIRST = re.compile(r"^\\d{4}([-/.])\\d{1,2}\\1\\d{1,2}(?!\\d)|^\\d{8}$")\n',
            '_YEAR_FIRST = re.compile(r"^\\d{4}-\\d{2}-\\d{2}")\n',
        )],
    },
    {
        "id": "L6",
        "title": "GRAB*FOOD becomes the merchant GRAB OOD and is filed under Transport",
        "edits": [
            ("core/transformer.py", "    name = name.replace('GRAB*FOOD', 'GRAB FOOD')\n", ""),
            ("core/transformer.py",
             r"r'^GRAB\*\s*(GPC-\S+|(?=\S*\d)[A-Z0-9-]+)'",
             r"r'^GRAB\*\s*(GPC-)?[A-F0-9]+\s*'"),
            ("core/categoriser.py", '    "grab*food":         "Food & Drink",\n', ""),
        ],
    },
    {
        "id": "L7",
        "title": "Transaction codes that the bank lists together are not recognised",
        "edits": [("transaction_codes_loader.py", '            if " / " in code:\n', "            if False:\n")],
    },
    {
        "id": "L8",
        "title": "One month's budget is compared with several months of spending",
        "edits": [
            ("app.py",
             "get_budget_variance(df_expenses, df_budgets, months_shown)",
             "get_budget_variance(df_expenses, df_budgets)"),
            ("app.py",
             "build_budget_vs_actual_chart(variance_df, months_shown)",
             "build_budget_vs_actual_chart(variance_df)"),
        ],
    },
    {
        "id": "L9",
        "title": "The first transfer with a person decides the category of all later ones",
        "edits": [
            ("dashboard/data.py", '    df.loc[two_way & (df["amount"] > 0), "category"] = "Income"\n', ""),
            ("dashboard/data.py", '    df.loc[two_way & (df["amount"] < 0), "category"] = "PayNow & FAST"\n', ""),
        ],
    },
]
