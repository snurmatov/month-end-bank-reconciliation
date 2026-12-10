# Month-end bank reconciliation (Python)

Automates the December 2026 bank reconciliation for Polder Seeds B.V., the fictional seeds distributor used in [fpa-budget-vs-actual](https://github.com/snurmatov/fpa-budget-vs-actual) and [13-week-cash-flow-forecast](https://github.com/snurmatov/13-week-cash-flow-forecast). The script matches the bank statement against the cash ledger, explains every open item, drafts the correcting journals and proves that the reconciliation balances to zero. All data is synthetic.

## Business question
At month end, finance must show that the cash ledger agrees with the bank, and explain every difference before the books close. Done by hand in Excel, this means ticking off dozens of lines and hunting for the few that do not match. Which items can a script clear automatically, and which ones need a person's judgement?

![Reconciliation statement](images/reconciliation.png)

## Data
| File | Content |
|---|---|
| `data/bank_statement_2026-12.csv` | 71 lines from a Rabobank-style export: date, description, reference, amount, running balance |
| `data/gl_cash_ledger_2026-12.csv` | 83 postings on ledger account 1100, including supplier payments sent in two batch runs |
| `data/opening_balances.csv` | Bank and ledger agreed at 30 November 2026 |

`scripts/generate_data.py` builds the files with a fixed random seed. It deliberately includes the problems a real month end throws up: three customers who paid without a reference, two batch payments, a mistyped amount, a duplicate posting, bank charges, interest, an unbooked direct debit, an unidentified receipt, a deposit in transit and two payments not yet cleared.

## Method
Matching runs from the strictest rule to the loosest, so a loose rule never overrides a certain match:

| Pass | Rule | Result |
|---|---|---|
| 1 | Reference and amount agree, one to one | 61 matches |
| 2 | One bank batch line equals the sum of the ledger payments in that batch | 2 matches (14 ledger lines) |
| 3 | Amount agrees and dates are within 3 days, with exactly one candidate on each side | 3 matches |
| 4 | Reference agrees but amount differs by up to 2% | 1 posting error, flagged and corrected by journal, never cleared silently |

Unmatched items are then classified with simple rules (Dutch and English bank wording, sign of the amount, a duplicate check against matched postings) and each bank-only item or ledger error gets a proposed journal.

## Results
- 66 of 71 bank lines (93%) matched automatically; 78 of 83 ledger lines cleared.
- Timing differences: a €45,300 deposit in transit and €28,710 of payments not yet cleared by the bank.
- Six proposed journals: car lease direct debit (€4,812), unidentified receipt to suspense (€8,420), interest (€312.55), bank charges (€186.40), reversal of a duplicate supplier payment (€6,380) and a €90 correction where €12,450 was keyed as €12,540.
- Adjusted bank and adjusted ledger both come to €1,816,127.81: no unexplained difference.

The script stops with an error if the reconciliation does not balance, so it cannot be signed off with a gap.

## Output
`output/bank_reconciliation_2026-12.xlsx` with sheets `Reconciliation`, `Matched`, `Unmatched_Bank`, `Unmatched_Ledger`, `Posting_Errors` and `Proposed_Journals`, plus CSV copies for upload to an ERP or review tool.

## How to run
```
pip install -r requirements.txt
python scripts/generate_data.py
python reconcile.py
pytest
```
Seven tests check that the reconciliation balances and that each rule does its job (batch matching, date-window matching, posting error, duplicate, timing differences, journals).

Tools: Python (pandas, openpyxl, pytest).
