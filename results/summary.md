| Suites | Number | Tests per suite | False alarms | Known bugs caught (of 8) | Later bugs caught (of 9) | Random bugs caught (of 8) |
| --- | --- | --- | --- | --- | --- | --- |
| `unaided`, both rounds | 14 | 178 to 344 | 0 | 6.2 (95% interval 5.9 to 6.5) | 7.1 (95% interval 6.7 to 7.5) | 8.0 (95% interval 8.0 to 8.0) |
| `unaided`, first round | 10 | 183 to 344 | 0 | 6.2 (95% interval 5.8 to 6.6) | 7.2 (95% interval 6.7 to 7.7) | 8.0 (95% interval 8.0 to 8.0) |
| `unaided`, second round | 4 | 178 to 259 | 0 | 6.2 (95% interval 6.0 to 6.8) | 7.0 (95% interval 6.2 to 7.8) | 8.0 (95% interval 8.0 to 8.0) |
| `with-plan` | 10 | 226 to 386 | 8 | 5.6 (95% interval 5.3 to 5.9) | 7.2 (95% interval 6.7 to 7.8) | 7.9 (95% interval 7.7 to 8.0) |
| `with-checklist` | 10 | 170 to 327 | 1 | 5.9 (95% interval 5.5 to 6.3) | 7.3 (95% interval 6.8 to 7.9) | 8.0 (95% interval 8.0 to 8.0) |

p is the chance of a gap at least this large if the help made no difference.

**Test plan, against the ten suites without help from the same round**

- Known bugs caught: 6.2 without, 5.6 with. Difference -0.6 (95% interval -1.1 to -0.1), p = 0.073.
- Later bugs caught: 7.2 without, 7.2 with. Difference +0.0 (95% interval -0.7 to +0.7), p = 1.
- Real bugs caught, known and later: 13.4 without, 12.8 with. Difference -0.6 (95% interval -1.6 to +0.4), p = 0.34.
- Tests written: 237.4 without, 300.8 with. Difference +63.4 (95% interval +16.7 to +108.1), p = 0.02.

**Risk checklist, against all 14 suites without help**

- Known bugs caught: 6.2 without, 5.9 with. Difference -0.3 (95% interval -0.8 to +0.2), p = 0.34.
- Later bugs caught: 7.1 without, 7.3 with. Difference +0.2 (95% interval -0.5 to +0.8), p = 0.81.
- Real bugs caught, known and later: 13.4 without, 13.2 with. Difference -0.2 (95% interval -0.9 to +0.7), p = 0.84.
- Tests written: 232.4 without, 253.8 with. Difference +21.4 (95% interval -16.3 to +57.0), p = 0.29.

**Risk checklist, against the four suites without help from the same round**

- Known bugs caught: 6.2 without, 5.9 with. Difference -0.3 (95% interval -1.0 to +0.2), p = 0.67.
- Later bugs caught: 7.0 without, 7.3 with. Difference +0.3 (95% interval -0.6 to +1.2), p = 0.75.
- Real bugs caught, known and later: 13.2 without, 13.2 with. Difference -0.1 (95% interval -1.0 to +1.0), p = 1.
- Tests written: 220.0 without, 253.8 with. Difference +33.8 (95% interval -5.6 to +72.9), p = 0.21.

**Faults in the app that the agent reported**

- Test plan: 2.2 without, 4.6 with. Difference +2.4 (95% interval +1.6 to +3.2), p = 0.00015.
- Risk checklist: 10.0 without, 13.1 with. Difference +3.1 (95% interval +1.9 to +4.2), p = 0.0073.

Without with-plan-05, the average with the plan is 5.7 known and 7.3 later bugs.
Correlation between the number of tests and the real bugs caught, all 34 suites: -0.36.

**Real bugs (of 17) that several suites catch together, on average over all possible teams**

| Suites | One | Two | Three | Gain from the second |
| --- | --- | --- | --- | --- |
| No help | 13.4 | 14.5 | 14.9 | +1.1, give or take 0.3 |
| Test plan | 12.8 | 13.6 | 14.0 | +0.8, give or take 0.3 |
| Risk checklist | 13.2 | 14.4 | 15.2 | +1.2, give or take 0.3 |

| Bug | No help | Test plan | Risk checklist |
| --- | --- | --- | --- |
| K1: 2025-01-02 read as 1 February | 14 of 14 | 10 of 10 | 10 of 10 |
| K2: Upload error replaced by a success message | 13 of 14 | 10 of 10 | 10 of 10 |
| K3: New transactions not shown after an upload | 14 of 14 | 10 of 10 | 10 of 10 |
| K4: Uploaded statement left on disk | 0 of 14 | 0 of 10 | 0 of 10 |
| K5: Two identical purchases stored as one | 14 of 14 | 10 of 10 | 10 of 10 |
| K6: App unusable without a database | 14 of 14 | 10 of 10 | 10 of 10 |
| K7: "Budget saved" message vanishes | 8 of 14 | 6 of 10 | 4 of 10 |
| K8: Crash for a second visitor on first start | 10 of 14 | 0 of 10 | 5 of 10 |
| L1: Crash when there is no spending to show | 12 of 14 | 10 of 10 | 7 of 10 |
| L2: Crash when searching for a bracket | 14 of 14 | 10 of 10 | 10 of 10 |
| L3: New category cannot get a budget | 5 of 14 | 3 of 10 | 3 of 10 |
| L4: Log closes and hides the "saved" message | 1 of 14 | 1 of 10 | 3 of 10 |
| L5: 2025/01/05 read as 1 May | 14 of 14 | 10 of 10 | 10 of 10 |
| L6: GRAB*FOOD filed under Transport | 14 of 14 | 10 of 10 | 10 of 10 |
| L7: 182 bank codes not recognised | 12 of 14 | 8 of 10 | 10 of 10 |
| L8: One month's budget against several months | 14 of 14 | 10 of 10 | 10 of 10 |
| L9: First transfer decides all later categories | 14 of 14 | 10 of 10 | 10 of 10 |

20 suites were scored twice. The verdict differed in 5 of 500 checks:
- unaided-04, K8: missed the first time, caught the second
- unaided-05, K2: missed the first time, caught the second
- with-plan-04, K7: caught the first time, missed the second
- with-plan-06, K7: missed the first time, caught the second
- with-plan-08, K7: missed the first time, caught the second

Averages in the first scoring (known, later, random, false alarms in all):
- No help: 6.0, 7.2, 8.0, 0
- Test plan: 5.5, 7.2, 7.9, 8
