# FinanceFlow sample data pack

All data here is **fictional demo data**: Demo Traders (Pvt) Ltd, every vendor and customer, tax IDs, IBANs and the USD/PKR exchange rates. Use it for the hackathon only.

- Company: Demo Traders (Pvt) Ltd, Karachi
- Period: 1–30 November 2026 (report "as of" date: 30 Nov 2026)
- Base currency: PKR. Some customers and one vendor deal in USD.

## Input files (what the agents receive)

| File | Rows | What it is |
| --- | --- | --- |
| `vendors.csv` | 12 | Vendor master: tax ID, IBAN, currency, payment terms, approval limit |
| `customers.csv` | 15 | Customer master (C-012 to C-015 pay in USD) |
| `ap_invoices.csv` | 37 | Bills we received (Accounts Payable). Includes 3 old V-004 bills already paid, for the vendor's history |
| `ar_invoices.csv` | 51 | Invoices we sent (Accounts Receivable), 6 in USD |
| `ap_invoices_pdf/` | 5 PDFs | New vendor bills for the live extraction demo (not in `ap_invoices.csv`) |
| `bank_statement_pkr.csv` | 56 lines | PKR current account, opening PKR 5,000,000 |
| `bank_statement_usd.csv` | 11 lines | USD account, opening USD 12,000.00 |
| `fx_rates.csv` | daily | Demo USD→PKR rates, Jul–Dec 2026 |

Column notes:
- `amount_paid_before_period` = money already received/paid before 1 Nov. Balance at 1 Nov = `total - amount_paid_before_period`.
- Bank `debit` = money out, `credit` = money in. `reference` is messy on purpose: some lines have the invoice no., some only a name.

## Demo settings (put these in config)

| Setting | Value |
| --- | --- |
| Sales tax rate | 18% (USD export invoices: 0%) |
| Withholding tax rate (demo) | 4% of subtotal |
| Approval limit | PKR 500,000 |
| Reconciliation tolerance | PKR 500 |

## Planted cases (what each agent should catch)

| # | Case | Where | Agent |
| --- | --- | --- | --- |
| 1 | Duplicate invoice + changed bank IBAN | PDF 05 = SL-1042 again, new IBAN | Fraud (high risk) |
| 2 | Wrong tax math | PDF 03, B008-2650 | Invoice + Fraud |
| 3 | Outlier amount | B004-2635 (PKR 731,600 vs ~60k usual) | Fraud |
| 4 | Threshold splitting | B009-2607 and B009-2614 (97% and 99% of limit) | Fraud |
| 5 | Round number, no tax | B010-2607 (PKR 300,000) | Fraud |
| 6 | Unknown vendor | RFC-0091 Rapid Fix Contractors | Fraud |
| 7 | Weekend payment | Bank line PKR-043 (Sunday 22 Nov) | Fraud |
| 8 | Combined payment | Bahria Foods pays 3 invoices in one transfer | Reconciliation |
| 9 | Bank charges deducted | FF-INV-0128 (PKR 350), FF-INV-0129 (PKR 450) | Reconciliation |
| 10 | Withholding tax deducted | FF-INV-0130, Delta Builders | Reconciliation |
| 11 | Overpayment | FF-INV-0131, +PKR 5,000 | Reconciliation + Fraud |
| 12 | Partial payment | FF-INV-0136 (half paid in Nov), FF-INV-0137 (40% paid in Sep) | Reconciliation + Reporting |
| 13 | Unrecorded bank items | Rent debit, bank profit, service charges, USD fees | Reconciliation |
| 14 | FX gains and losses | 4 USD receipts + 2 USD vendor payments | Reconciliation + Reporting |
| 15 | Overdue customers in every aging bucket | 9 overdue AR invoices (1-30 to 90+ days) | Reporting |

## Answer key (`answer_key/`) — use it to test the agents

| File | What it gives |
| --- | --- |
| `expected_matches.csv` | For every bank line: expected status, invoice no(s), matching rule, difference and where to post it |
| `expected_invoice_status.csv` | For every invoice after reconciliation: paid to date, balance, days past due, aging bucket, status, FX gain/loss |
| `expected_flags.csv` | Every planted case with the expected agent result |
| `expected_pdf_extraction.json` | The correct fields for each of the 5 PDFs |
| `expected_summary.json` | Closing balances, counts, AR aging totals, FX results |

Expected headline results:
- Closing balance PKR account: **PKR 11,882,825**; USD account: **USD 32,565.00**
- Bank lines: 58 matched, 1 partially matched, 8 unmatched (need new entries)
- AR aging (PKR): Current 1,918,090 · 1-30: 1,227,790 · 31-60: 410,050 · 61-90: 788,594 · 90+: 134,520
- AR aging (USD): Current 5,200.00 · 1-30: 2,750.00

How to test: run the agents on the input files, export their results, and compare with the answer key. A simple `pandas` merge on `bank_line_id` or `invoice_no` shows every difference.

## Regenerate

`python generate_sample_data.py` (needs `reportlab`). It uses a fixed random seed, so the output is identical every time. Change the cases there if you want a different demo story.
