# Can you rely on AI-written tests?

[![Results](https://github.com/Capacesse/AI-Test-Evaluation-2026/actions/workflows/results.yml/badge.svg)](https://github.com/Capacesse/AI-Test-Evaluation-2026/actions/workflows/results.yml)

This experiment grew out of the automated tests for my [Personal Finance Tracker](https://github.com/Capacesse/Personal-Finance-Tracker-2026). If Claude writes the test suite for a working app, how many later bugs would those tests catch? And does it help to give it a test plan, or a checklist of common risks?

**[See which bugs got away](https://capacesse.github.io/AI-Test-Evaluation-2026/):** on this page, you send out the agents yourself.

[![A specimen box with 17 pins, one for each bug. Thirteen hold an insect. The other four are empty, because the tests of this agent missed those bugs.](docs/box.png)](https://capacesse.github.io/AI-Test-Evaluation-2026/)

**In short**

- **An AI-written suite is a good safety net with holes in it.** After 45 minutes of work, a suite caught 13 of 17 real bugs on average.
- **Neither the test plan nor the checklist changed that number.** A second agent did: without any help, one suite caught 13.4 and two together 14.5.
- **The checklist did widen the view.** Every suite written with it also tests what happens when saving fails and how the page looks on a phone. Its agents reported more faults in the app as well: 13 on average, against 10 without it.
- **Random code changes flatter a test suite.** By that common measure, 33 of the 34 suites were perfect.

## Results

34 Claude agents each had 45 minutes to write a test suite for the same app. Each suite was then run on 25 copies of the app, with one bug in each.

| Average per suite                              | No help (14 suites) | Test plan (10 suites) | Risk checklist (10 suites) |
| ---------------------------------------------- | ------------------- | --------------------- | -------------------------- |
| Random code changes caught (of 8)              | 8.0                 | 7.9                   | 8.0                        |
| Real bugs caught (of 17)                       | 13.4                | 12.8                  | 13.2                       |
| Tests written                                  | 232                 | 301                   | 254                        |
| Suites with tests that fail on the correct app | none                | 4 (8 tests)           | 1 (1 test)                 |

**1. Help did not lead to more caught bugs.**
- With groups of this size, only a gap of about one bug or more would show up reliably, so a small effect is still possible. 
- The score also has a blind spot of its own, see point 7.

![Chart of the real bugs that at least one suite missed. The groups differ by at most 30 percentage points for every bug but one. The crash for a second visitor was caught by 71% of the suites without help, by half of those with the checklist and by none with the test plan.](results/bugs_caught.png)

**2. Repeating the control group put a conclusion in doubt.** 
- In the first round, nine of ten suites without help caught a crash that only a second visitor sees. 
- With the test plan, none did. The first version of this page concluded that the plan had moved the agents' attention away from it. 
- For the second round, four more suites were written without help, as a check, and one of them caught that crash. So the plan may not be the reason. It could be chance, or something else that differed between the rounds.

**3. One bug got past all 34 suites.** 
- The app used to leave every uploaded bank statement on disk in plain text. 
- Nothing on screen shows this, and none of the suites checks for it. 
- The checklist asks what is left behind when someone closes an account, but not when someone uploads a file.

**4. A perfect score on random bugs says little about real ones.** 
- A common way to grade a test suite is mutation testing: make small random changes to the code and count how many the tests notice. 
- By that measure these suites were almost flawless, yet each of them missed between one and six of the 17 real bugs.

**5. More tests did not mean more protection.** 
- The smallest suite, with 170 tests, caught 13 real bugs. 
- The largest, with 386, caught 12.

![Scatter chart of 34 suites. The number of real bugs caught stays between 11 and 16 of 17, whether a suite has 170 tests or 386.](results/tests_vs_bugs.png)

**6. The browser tests were fragile.** 
- Five suites contain tests that fail although nothing is wrong with the app, nine in all. 
- Seven of them edit one of the app's tables. These pass on a busy computer and fail on an idle one, so they could look fine to the agent that wrote them.

**7. The checklist widened the view, but my bugs could not show it.** 
- All ten suites written with it test what happens when the database fails or is busy, and all ten open the page on a phone. 
- Of the 24 other suites, one tests a failing database and none a phone. 
- None of the 17 bugs is of that kind, so the score says nothing about it.

It does show in the agents' notes. Every agent also listed faults it had noticed in the app itself. 

In the second round, those with the checklist reported 13.1 on average and those without 10.0. They looked in different places:

| Fault in the app                                                                     | Reported with the checklist | Reported without it |
| ------------------------------------------------------------------------------------ | --------------------------- | ------------------- |
| A budget typed while someone else saves is lost, and the page says that it was saved | 9 of 10                     | 0 of 4              |
| A Python error is shown instead of a reason                                          | 10 of 10                    | 0 of 4              |
| The reset command deletes the data before it reads the new file                      | 8 of 10                     | 1 of 4              |
| A search throws away unsaved changes                                                 | 7 of 10                     | 0 of 4              |
| On a phone, the sidebar covers the page                                              | 5 of 10                     | 0 of 4              |
| Insurance payments are filed under Government                                        | 4 of 10                     | 4 of 4              |
| An error message names the wrong line of the file                                    | 2 of 10                     | 4 of 4              |

The last two rows show the other side: some faults in the details of the data were reported less often with the checklist.

**8. Asking twice helped more than any instruction.** 

The agents miss different bugs, so two suites together catch more than one:

| Real bugs caught (of 17), on average | One suite | Two together | Three together |
| ------------------------------------ | --------- | ------------ | -------------- |
| No help                              | 13.4      | 14.5         | 14.9           |
| Test plan                            | 12.8      | 13.6         | 14.0           |
| Risk checklist                       | 13.2      | 14.4         | 15.2           |

This comparison was not planned before the experiment. Each number is the average over all possible pairs or groups of three. Part of the gain is simply that the better of two suites is included: in 45 of the 91 pairs without help, both together caught no more than the better one. But without planted bugs, nobody knows which one that is.

Counting two pilot runs, all agents together found 34 real defects that the app's own tests had missed. All are now fixed: see defects 12 to 24, 30 to 36 and 38 to 51 in the app's [defect log](https://github.com/Capacesse/Personal-Finance-Tracker-2026/blob/main/TESTING.md).

## What I take from it

- **Let AI write the first version of a suite,** and expect it to miss about one real bug in four.
- **Ask a second agent if a bug would be expensive.** It costs another 45 minutes, and it helped where a longer instruction did not.
- **Give it a list of common risks.** It costs one page, and it makes the agent look at failures and small screens, which it otherwise leaves out.
- **Repeat the control group.** Without those four extra suites, a doubtful explanation would still stand here as a fact.
- **Run the suite on a second machine** before relying on it.
- **Read what the agent says about the app.** That is where many of the defects were.

## Which bugs got through

| Bug                                        | Group | No help  | Test plan | Risk checklist |
| ------------------------------------------ | ----- | -------- | --------- | -------------- |
| Upload error replaced by a success message | Known | 13 of 14 | 10 of 10  | 10 of 10       |
| 182 bank codes not recognised              | Later | 12 of 14 | 8 of 10   | 10 of 10       |
| Crash when there is no spending to show    | Later | 12 of 14 | 10 of 10  | 7 of 10        |
| "Budget saved" message vanishes            | Known | 8 of 14  | 6 of 10   | 4 of 10        |
| Crash for a second visitor on first start  | Known | 10 of 14 | 0 of 10   | 5 of 10        |
| New category cannot get a budget           | Later | 5 of 14  | 3 of 10   | 3 of 10        |
| Log closes and hides the "saved" message   | Later | 1 of 14  | 1 of 10   | 3 of 10        |
| Uploaded statement left on disk            | Known | 0 of 14  | 0 of 10   | 0 of 10        |

The other nine real bugs were caught by all 34 suites. They are listed in `bugs.py`.

## How it works

1. **The app** is my [Personal Finance Tracker](https://github.com/Capacesse/Personal-Finance-Tracker-2026), a Python, SQLite and Streamlit dashboard.
2. **An agent writes a test suite** for the correct app in 45 minutes. Each one is a new Claude Opus 5.6 agent. It gets the code without its comments and a description of what the app should do, but no existing tests and no mention of past bugs.
3. **The suite is scored** on 25 broken copies of the app.
4. **This is repeated** at least ten times for each condition, because the same task gives a different suite every time:

| Condition        | What the agent gets                                                                                                    | Suites                                 |
| ---------------- | ---------------------------------------------------------------------------------------------------------------------- | -------------------------------------- |
| `unaided`        | The app and the description                                                                                            | 10 in the first round, 4 in the second |
| `with-plan`      | The same, plus a test plan that I asked Claude to draft before any trial was run                                       | 10 in the first round                  |
| `with-checklist` | The same, plus a one-page checklist of common risks. Another Claude agent wrote it without seeing the app or the bugs. | 10 in the second round                 |

The rules of the second round were written down before it began. See [round_two.md](round_two.md).

### How a suite is scored

- It runs twice on the correct app. A test that fails there is a **false alarm** and is ignored from then on.
- It then runs on each broken copy. The bug counts as **caught** if at least one remaining test fails, and fails again on a second, fresh copy.
- The suites are scored one after the other. The 20 suites of the first round were scored twice, at least six hours apart, and the two scorings agreed on 495 of 500 checks. The numbers above come from the second one.

### Three kinds of bugs

| Kind       | Where they come from                                                                                                  |
| ---------- | --------------------------------------------------------------------------------------------------------------------- |
| Known (8)  | Defects 1 to 8 in the app's log. Claude knew them when it drafted the test plan, so the plan could lean towards them. |
| Later (9)  | Defects 12 to 20, found by the two pilot runs after the plan was written. They are the fair test of the plan.         |
| Random (8) | Small code changes picked by a script (`tools/make_hidden_bugs.py`) and kept sealed until all suites were written.    |

Whoever wrote the checklist had seen none of them, so all of them are a fair test of the checklist.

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
python bench.py score unaided-15    # score the tests in that folder
python analyse.py                   # summarise all scores
python page/build.py                # make the web page from them
```

`check` takes about 10 minutes, and scoring a suite about half an hour. Trial folders are created next to this project, not inside it, so that an agent cannot see the bugs.

## Files

| Path                | What it is                                                                                         |
| ------------------- | -------------------------------------------------------------------------------------------------- |
| `bench.py`          | Makes the broken copies, runs the suites and saves the scores                                      |
| `analyse.py`        | Averages, intervals and the charts above                                                           |
| `bugs.py`           | The 17 real bugs, as small code edits                                                              |
| `hidden_bugs.dat`   | The eight random bugs, packed so that nobody reads them by accident                                |
| `app/`              | The correct app: a copy of the Finance Tracker with defects 1 to 20 fixed                          |
| `workspace/`        | The task, app description and test helpers that an agent receives                                  |
| `test_plan.md`      | The test plan                                                                                      |
| `risk_checklist.md` | The checklist                                                                                      |
| `round_two.md`      | The rules of the second round                                                                      |
| `reference_tests/`  | One test per real bug, used by `check`                                                             |
| `control_tests/`    | The app's own Python tests, used by `check`                                                        |
| `results/`          | Scores, the faults that agents reported, and every suite that was scored. Start with `summary.md`. |
| `page/`, `docs/`    | The parts of the web page, and the finished page                                                   |
| `results_tests/`    | Checks that this README and the page say the same as the scores. They run with every push.         |

## Limits

- **It measures protection, not discovery.** An agent sees the correct code, so the scores show whether its tests catch a bug that is added later.
- **It is small.** One app, 25 bugs and 34 suites. The results describe this app, not AI-written tests in general.
- **The bugs do not cover every risk.** None is about a failing database or a small screen, so tests for those bring no points.
- **It tests one plan and one checklist.** Claude wrote both. A plan by an experienced tester may do better.
- **The later bugs were found by the same kind of agent,** so they may be easier than average for these agents to catch.
- **The first round was not mixed in time.** All suites without a plan were written before those with one, about ten hours apart. In the second round, a day later, the two groups were mixed. Whether the agents' settings stayed exactly the same throughout was not checked.
- **The opening messages differed.** The one of the second round asks for faults in the app. The one of the first round was not kept. So the number of reported faults can only be compared within a round.
- **Two trials were replaced.** A usage limit stopped `with-checklist-04` and `unaided-13` a few minutes after they had started, before they had written a test. New agents took their places.
- **The trials were not fully separate.** They ran two at a time on one small machine, and some agents stopped each other's test runs by accident. File access was logged, and no agent opened another's tests. One agent (`with-plan-05`) did see the end of the output of two earlier test runs: a few test names and two failures, nothing about the bugs. Another (`with-checklist-07`) once opened the running dashboard of the agent beside it, which was the same app.
- **The faults that agents reported were counted by hand** from their final messages. In the first round, that comparison was not planned in advance.
- **The app is public.** A model may have seen it, or its defect log, during training.

## Credits

I built the app under test and chose this experiment. I reviewed and approved the test plan before any agent used it, and checked the finished bench. Claude drafted the plan, wrote the code and ran the trials at my request.