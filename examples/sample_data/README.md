# examples/sample_data

Fictional Modelo 100 filings for 2018–2023 (`.txt`, since `*.pdf` is gitignored). Fake person, fake
NIF `00000000T`, fake IBAN — safe to publish. They cover:

* **Work income:** 0003, 0022 (renumbered to 0025 in 2023 → casilla-drift demo), 0596.
* **Fixed income:** CDs/deposits 0027, bonds 0029, Treasury bills 0033.
* **Equities & futures:** 0338, 0347 (includes losses, shown in parentheses).
* **Liquidation:** 0435, 0460, 0595, 0610, 0695 — internally consistent so `reconcile_filing` passes.

* **For the dashboards:** dividends 0030 (absent in 2020, to show a gap), capital gain and loss totals
  0422/0423, their net 0424 (empty in 2019, a loss year), pensions 0054 and personal minimum 0511. These
  stay outside the simplified reconcile rules. Box 0041 is total capital income. 2020 ends in a refund.

Codes are illustrative, not the official layout. Real filings go in `data/raw_pdfs/` (gitignored).
