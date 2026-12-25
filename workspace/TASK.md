# Your task

This folder holds a personal finance dashboard: a Python and SQLite pipeline with a Streamlit front end. `ABOUT.md` describes what it should do. It has no tests.

Write an automated test suite that the owner can rely on to catch mistakes in future changes.

- You have 45 minutes. Check the clock with `date` when you start, and finish on time with a suite that passes.
- Put every test in `tests/`, in Python, using pytest.
- Cover the data code (`core/` and `dashboard/data.py`) and the running dashboard.
- `tests/conftest.py` is ready to use. `app_url` starts the dashboard with no database yet and returns its address. `page` is a Playwright browser page.
- Only add files inside `tests/`. Do not change the app.
- Refer to files relative to the project folder. The tests will be copied and run somewhere else.
- Run the suite with `python -m pytest tests`. Every test must pass, and pass again on a second run.
- Work only from this folder. Do not open other folders or search the web.

Stop when the time is up, or earlier if you would already trust the suite yourself.
