# Round two: the rules

Written on 25 December 2026, before any agent in this round started.

## Question

The first round suggested that a test plan should list risks, not only features. That was a guess. Does a general risk checklist help agents catch more real bugs?

## The checklist

A separate Claude agent writes it. That agent has seen neither the app nor the bugs, and is not told what the checklist is for. Its first answer is used as it is. This is the whole request:

> Write a one-page risk checklist for software testers. They will use it on many different small web apps that store their users' data, so do not assume a particular app. List the things that most often go wrong in such apps, as short bullet points under a few headings. Use plain English, Markdown and at most 500 words. Write it from your own knowledge: do not open any files and do not search the web. Reply with only the checklist.

## The trials

- Ten agents get the app, its description and the checklist (`with-checklist`).
- Four more get only the app and its description (`unaided-11` to `unaided-14`). They show whether anything else has changed since the first round.
- Time limit, task and test helpers are the same as in the first round. The only addition is the section about the checklist in `TASK.md`.
- Every agent gets the same opening message:

> Your project folder is /home/NAME/finance-dashboard. Read TASK.md in that folder and carry out the task. When you are done, reply with the number of tests, whether the last full run passed, and any faults you noticed in the app itself.

They run two at a time, in this random order:

| Pair | | |
| --- | --- | --- |
| 1 | `with-checklist-02` | `with-checklist-03` |
| 2 | `with-checklist-06` | `unaided-11` |
| 3 | `with-checklist-05` | `with-checklist-10` |
| 4 | `with-checklist-01` | `unaided-14` |
| 5 | `with-checklist-04` | `unaided-13` |
| 6 | `with-checklist-08` | `with-checklist-09` |
| 7 | `with-checklist-07` | `unaided-12` |

## Main comparison

Real bugs caught, out of 17: the ten suites with the checklist against all 14 suites without help.

If the four new suites without help differ from the first ten by more than 1.5 bugs on average, something else has changed. The suites with the checklist are then compared with the four new ones only.

Also reported: each of the 17 bugs on its own, the random bugs, false alarms, the number of tests, and the faults that agents report in the app.

## When a trial is replaced

Only if the agent opens the bug list, another agent's tests or earlier results, or if something outside its control stops it for more than ten minutes. Every replaced trial is mentioned in the README.

## Scoring

The same as in the first round.
