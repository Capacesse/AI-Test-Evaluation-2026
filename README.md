# Can you rely on AI-written tests?

An experiment. If Claude writes the test suite for a working app, how many later bugs would those tests catch? And does it help to give it a written test plan?

**In short**

- **An AI-written suite is a good safety net with holes in it.** After 45 minutes of work, a suite caught 13 of 17 real bugs on average.
- **The test plan did not help to catch more bugs.** It changed which ones were caught.
- **Random code changes flatter a test suite.** By that common measure, 19 of the 20 suites were perfect.

## Results

Twenty Claude agents each had 45 minutes to write a test suite for the same app. Ten of them were also given a test plan. Each suite was then run on 25 copies of the app, with one bug in each.

| Average per suite                              | Without a plan | With the plan |
| ---------------------------------------------- | -------------- | ------------- |
| Random code changes caught (of 8)              | 8.0            | 7.9           |
| Real bugs caught, known from the start (of 8)  | 6.2            | 5.6           |
| Real bugs caught, found later (of 9)           | 7.2            | 7.2           |
| Tests written                                  | 237            | 301           |
| Faults in the app that the agent reported      | 2.2            | 4.6           |
| Suites with tests that fail on the correct app | none           | 4 (8 tests)   |

**1. The plan did not help to catch more bugs.** The bugs found later are the fair test, because nobody knew them when the plan was written. The suites without a plan caught 7.2 of 9, and those with it 7.2. With ten suites in each group, only a gap of about one bug or more would show up reliably, so a small effect is still possible.

**2. It moved the blind spots.** Nine of the ten suites without a plan caught a crash that only a second visitor sees. With the plan, none did. The plan covers the first start of the app but never mentions two visitors at once. That one crash is the whole reason why they did worse on the known bugs.

![Chart of the 17 real bugs, showing how many of ten suites caught each one without and with the plan. Nine bugs were caught by every suite. The largest gap is the crash for a second visitor.](results/bugs_caught.png)

**3. One bug got past all 20 suites.** The app used to leave every uploaded bank statement on disk in plain text. Nothing on screen shows this, and none of the suites checks for it.

**4. A perfect score on random bugs says little about real ones.** A common way to grade a test suite is mutation testing: make small random changes to the code and count how many the tests notice. By that measure these suites were almost flawless, yet each of them missed between 2 and 6 of the 17 real bugs.

**5. More tests did not mean more protection.** The suites with the plan had about 27% more tests, and caught no more bugs.

![Scatter chart of 20 suites. The number of real bugs caught stays between 11 and 15 of 17, whether a suite has 183 tests or 386.](results/tests_vs_bugs.png)

**6. The browser tests were fragile.** Four suites contain tests that fail although nothing is wrong with the app, eight in all. Seven of them edit one of the app's tables. They pass on a busy computer and fail on an idle one, so they could look fine to the agent that wrote them.

**7. The agents' notes were as useful as their tests.** Every agent also listed faults it had noticed in the app itself. With the plan, they reported about twice as many. Counting two pilot runs, the agents found 19 real defects that the app's own tests had missed. All are now fixed: see defects 12 to 24 and 30 to 35 in the app's [defect log](https://github.com/Capacesse/Personal-Finance-Tracker-2026/blob/main/TESTING.md).

## What I take from it

- **Let AI write the first version of a suite,** and expect it to miss about one real bug in four.
- **Put risks in the plan, not only features.** What if two people use it at once? What is left behind on disk? A plan steers attention, so whatever it leaves out may get less of it.
- **Run the suite on a second machine** before relying on it.
- **Read what the agent says about the app.** That is where many of the defects were.

## Which bugs got through

| Bug                                        | Group | Caught without a plan | Caught with the plan |
| ------------------------------------------ | ----- | --------------------- | -------------------- |
| Upload error replaced by a success message | Known | 9 of 10               | 10 of 10             |
| Crash when there is no spending to show    | Later | 9 of 10               | 10 of 10             |
| 182 bank codes not recognised              | Later | 8 of 10               | 8 of 10              |
| "Budget saved" message vanishes            | Known | 4 of 10               | 6 of 10              |
| Crash for a second visitor on first start  | Known | 9 of 10               | 0 of 10              |
| New category cannot get a budget           | Later | 5 of 10               | 3 of 10              |
| Log closes and hides the "saved" message   | Later | 0 of 10               | 1 of 10              |
| Uploaded statement left on disk            | Known | 0 of 10               | 0 of 10              |

The other nine real bugs were caught by all 20 suites. They are listed in `bugs.py`.

## How it works

1. **The app** is my [Personal Finance Tracker](https://github.com/Capacesse/Personal-Finance-Tracker-2026), a Python, SQLite and Streamlit dashboard.
2. **An agent writes a test suite** for the correct app in 45 minutes. Each one is a new Claude Opus 5.6 agent. It gets the code without its comments and a description of what the app should do, but no existing tests and no mention of past bugs.
3. **The suite is scored** on 25 broken copies of the app.
4. **This is repeated** ten times for each of two conditions, because the same task gives a different suite every time:

| Condition   | What the agent gets                                                              |
| ----------- | -------------------------------------------------------------------------------- |
| `unaided`   | The app and the description                                                      |
| `with-plan` | The same, plus a test plan that I asked Claude to draft before any trial was run |

### How a suite is scored

- It runs twice on the correct app. A test that fails there is a **false alarm** and is ignored from then on.
- It then runs on each broken copy. The bug counts as **caught** if at least one remaining test fails, and fails again on a second, fresh copy.
- Every suite was scored twice, at least six hours apart. The two scorings agreed on 495 of 500 checks. The numbers above come from the second one, in which the suites ran one after the other.

### Three kinds of bugs

| Kind       | Where they come from                                                                                                  |
| ---------- | --------------------------------------------------------------------------------------------------------------------- |
| Known (8)  | Defects 1 to 8 in the app's log. Claude knew them when it drafted the test plan, so the plan could lean towards them. |
| Later (9)  | Defects 12 to 20, found by the two pilot runs after the plan was written. They are the fair test of the plan.         |
| Random (8) | Small code changes picked by a script (`tools/make_hidden_bugs.py`) and kept sealed until all suites were written.    |

## The pilot

Two agents first did the same task with no time limit. They took about four hours each and wrote 169 and 174 tests. The pilot changed the experiment in three ways:

- **It found defects 12 to 20,** which were fixed before the main trials.
- **It led to the 45-minute limit,** which is closer to how people really use these tools.
- **It showed that the agents test their own tests.** Without being asked, they broke copies of the app on purpose to see whether their tests would notice. Most agents in the main trials did the same, which may be why the random bugs were so easy for them.

## Run it

Needs Python 3.12 or later.

```bash
pip install -r requirements.txt
python -m playwright install chromium

python bench.py check               # prove that every broken copy is really broken
python bench.py new unaided         # make a folder for an agent to write tests in
python bench.py score unaided-01    # score the tests in that folder
python analyse.py                   # summarise all scores
```

`check` takes about 10 minutes, and scoring a suite about half an hour. Trial folders are created next to this project, not inside it, so that an agent cannot see the bugs.

## Files

| Path               | What it is                                                                                         |
| ------------------ | -------------------------------------------------------------------------------------------------- |
| `bench.py`         | Makes the broken copies, runs the suites and saves the scores                                      |
| `analyse.py`       | Averages, intervals and the charts above                                                           |
| `bugs.py`          | The 17 real bugs, as small code edits                                                              |
| `hidden_bugs.dat`  | The eight random bugs, packed so that nobody reads them by accident                                |
| `app/`             | The correct app: a copy of the Finance Tracker with defects 1 to 20 fixed                          |
| `workspace/`       | The task, app description and test helpers that an agent receives                                  |
| `test_plan.md`     | The test plan                                                                                      |
| `reference_tests/` | One test per real bug, used by `check`                                                             |
| `control_tests/`   | The app's own Python tests, used by `check`                                                        |
| `results/`         | Scores, the faults that agents reported, and every suite that was scored. Start with `summary.md`. |

## Limits

- **It measures protection, not discovery.** An agent sees the correct code, so the scores show whether its tests catch a bug that is added later.
- **It is small.** One app, 25 bugs and 20 suites. The results describe this app, not AI-written tests in general.
- **It tests one plan.** Claude drafted it. A plan by an experienced tester, or one that lists risks, may do better.
- **The later bugs were found by the same kind of agent,** so they may be easier than average for these agents to catch.
- **The groups were not mixed in time.** All suites without a plan were written before those with one, about ten hours apart. The agents were started in the same way, but whether their settings stayed exactly the same was not checked.
- **The trials were not fully separate.** They ran two at a time on one small machine, and some agents stopped each other's test runs by accident. File access was logged, and no agent opened another's tests. One agent (`with-plan-05`) did see the end of the output of two earlier test runs: a few test names and two failures, nothing about the bugs. Without its suite, the averages with the plan are 5.7 and 7.3 instead of 5.6 and 7.2.
- **The faults that agents reported were counted by hand** from their final messages. That comparison was not planned in advance.
- **The app is public.** A model may have seen it, or its defect log, during training.

## Credits

I built the Personal Finance Tracker, then asked Claude to help me test it and find its bugs. Of the eight known bugs, I found the crash for a second visitor myself by restarting the live demo, and the vanishing "budget saved" message came up in a budget test I had planned.

For this experiment, I reviewed and approved the test plan before any agent used it, and checked the finished bench. Claude drafted the plan, wrote the bench code and ran the trials at my request.
