| Condition | Suites | Tests per suite | False alarms | Known bugs caught (of 8) | Later bugs caught (of 9) | Random bugs caught (of 8) |
| --- | --- | --- | --- | --- | --- | --- |
| `unaided` | 10 | 183 to 344 | 0 | 6.2 (95% interval 5.8 to 6.6) | 7.2 (95% interval 6.7 to 7.7) | 8.0 (95% interval 8.0 to 8.0) |
| `with-plan` | 10 | 226 to 386 | 8 | 5.6 (95% interval 5.3 to 5.9) | 7.2 (95% interval 6.7 to 7.8) | 7.9 (95% interval 7.7 to 8.0) |

p is the chance of a gap at least this large if the plan made no difference.

- Known bugs caught: 6.2 without the plan, 5.6 with it. Difference -0.6 (95% interval -1.1 to -0.1), p = 0.073.
- Later bugs caught: 7.2 without the plan, 7.2 with it. Difference +0.0 (95% interval -0.7 to +0.7), p = 1.
- Real bugs caught, known and later: 13.4 without the plan, 12.8 with it. Difference -0.6 (95% interval -1.6 to +0.4), p = 0.34.
- Tests written: 237.4 without the plan, 300.8 with it. Difference +63.4 (95% interval +16.7 to +108.1), p = 0.02.
- Faults in the app that the agent reported: 2.2 without the plan, 4.6 with it. Difference +2.4 (95% interval +1.6 to +3.2), p = 0.00015.

Without with-plan-05, the average with the plan is 5.7 known and 7.3 later bugs.
Correlation between the number of tests and the real bugs caught: -0.49.

| Bug | Without the plan | With the plan |
| --- | --- | --- |
| K1: 2025-01-02 read as 1 February | 10 of 10 | 10 of 10 |
| K2: Upload error replaced by a success message | 9 of 10 | 10 of 10 |
| K3: New transactions not shown after an upload | 10 of 10 | 10 of 10 |
| K4: Uploaded statement left on disk | 0 of 10 | 0 of 10 |
| K5: Two identical purchases stored as one | 10 of 10 | 10 of 10 |
| K6: App unusable without a database | 10 of 10 | 10 of 10 |
| K7: "Budget saved" message vanishes | 4 of 10 | 6 of 10 |
| K8: Crash for a second visitor on first start | 9 of 10 | 0 of 10 |
| L1: Crash when there is no spending to show | 9 of 10 | 10 of 10 |
| L2: Crash when searching for a bracket | 10 of 10 | 10 of 10 |
| L3: New category cannot get a budget | 5 of 10 | 3 of 10 |
| L4: Log closes and hides the "saved" message | 0 of 10 | 1 of 10 |
| L5: 2025/01/05 read as 1 May | 10 of 10 | 10 of 10 |
| L6: GRAB*FOOD filed under Transport | 10 of 10 | 10 of 10 |
| L7: 182 bank codes not recognised | 8 of 10 | 8 of 10 |
| L8: One month's budget against several months | 10 of 10 | 10 of 10 |
| L9: First transfer decides all later categories | 10 of 10 | 10 of 10 |

20 suites were scored twice. The verdict differed in 5 of 500 checks:
- unaided-04, K8: missed the first time, caught the second
- unaided-05, K2: missed the first time, caught the second
- with-plan-04, K7: caught the first time, missed the second
- with-plan-06, K7: missed the first time, caught the second
- with-plan-08, K7: missed the first time, caught the second

Averages in the first scoring (known, later, random, false alarms in all):
- Without a plan: 6.0, 7.2, 8.0, 0
- With the plan: 5.5, 7.2, 7.9, 8
