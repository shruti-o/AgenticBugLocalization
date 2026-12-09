# Preliminary results — Fall 2026

These metrics were extracted from the original saved evaluation JSON files and the single-log deterministic experiment. The detailed original simulation evidence and saved LLM findings are withheld from the public package until redistribution rights are confirmed; they remain in the contributor's original archive. This directory contains aggregate results, not a replacement for the full evidence files.

| Metric | Regression Trial 12 | Regression Trial 13 | Single-File Trial 1 |
|---|---:|---:|---:|
| Simulation logs | 22 | 22 | 1 |
| Passed / failed simulations | 18 / 4 | 18 / 4 | 0 / 1 |
| LLM calls | 4 | 4 | 4 |
| Elapsed seconds | 108.546 | 103.562 | 85.174 |
| Input tokens | 29,739 | 30,930 | 21,883 |
| Output tokens | 11,942 | 10,857 | 8,797 |
| Total tokens | 41,681 | 41,787 | 30,680 |
| Findings | 13 | 13 | 11 |
| Complete reference coverage | 10/13 | 13/13 | 11/11 |
| Valid evidence references | 43/43 | 49/49 | 39/39 |
| Cited affected-run claims | 27/33 | 38/38 | 11/11 |
| Consistency checks passed | 24/24 | 24/24 | 9/9 |
| Evidence requests | 4 | 4 | 4 |

Trial 13 improved citation coverage relative to Trial 12. Single-File Trial 1 demonstrates that the four-stage regression pipeline can operate on one failing simulation. Its input is different, so lower elapsed time and token usage are not a controlled architecture comparison. The 30 KiB budget retained 29.92 KiB of selected evidence in Trial 13 and 18.67 KiB in Single-File Trial 1. Both saved evaluations were re-run offline while preparing this package and exactly matched the original reports, with no new LLM calls.

## Native single-log deterministic trial

The experimental single-log analyzer grouped 79 error reports into 63 failure occurrences, with eight recurring failure signatures, one unique signature, seven recurring sequence patterns, 42 packets and 112 transaction records. Its selector reduced a 473.50 KiB summary to 29.37 KiB. It retained 13/13 prior packets and 23/29 prior transaction records, but no explicit mismatch entries (0/6) and no examples supporting recurring sequences. The selected output matched the original saved JSON when rerun offline. These results identify an evidence prioritization limitation; the native pipeline has not yet been connected to the LLM.

## Interpretation

The consistency metrics measure agreement with the extracted deterministic evidence. Reference validity measures whether references resolve to supplied records, not whether the LLM interpreted those records correctly. The reported results are preliminary, not evidence of final end-to-end bug-localization accuracy. No fresh live API tests or simulation runs were performed during repository preparation. The supplied parser and source files passed Python syntax parsing; the original environment lockfile and raw simulation logs were not supplied.
