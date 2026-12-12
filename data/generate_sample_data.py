"""
FinanceFlow sample data generator (AGENT STACK 48 hackathon demo)

All companies, people, tax IDs, IBANs and exchange rates are FICTIONAL demo data.
Run:  python generate_sample_data.py   -> writes everything into ./sample_data/
Fixed random seed, so every run produces exactly the same files.
"""
import csv, json, os, random
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

SEED = 42
rnd = random.Random(SEED)
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample_data")
os.makedirs(os.path.join(OUT, "ap_invoices_pdf"), exist_ok=True)
os.makedirs(os.path.join(OUT, "answer_key"), exist_ok=True)

COMPANY = "Demo Traders (Pvt) Ltd"
PERIOD_START, PERIOD_END = date(2026, 11, 1), date(2026, 11, 30)
AS_OF = PERIOD_END
GST = Decimal("0.18")            # demo sales tax rate
WHT_RATE = Decimal("0.04")       # demo withholding tax rate (on subtotal)
APPROVAL_LIMIT = Decimal("500000")
TOL_PKR = Decimal("500")         # reconciliation tolerance (bank charges)
OPEN_PKR, OPEN_USD = Decimal("5000000"), Decimal("12000.00")


def money(x, cur="PKR"):
    q = Decimal("1") if cur == "PKR" else Decimal("0.01")
    return Decimal(x).quantize(q, rounding=ROUND_HALF_UP)


def d(s):
    return date.fromisoformat(s)


def nov_weekday(lo=2, hi=30):
    """Random November date that is not a Sunday (only one planted weekend payment)."""
    while True:
        x = date(2026, 11, rnd.randint(lo, hi))
        if x.weekday() != 6:
            return x


def not_sunday(x):
    return x + timedelta(days=1) if x.weekday() == 6 else x


def write_csv(path, rows, cols):
    with open(os.path.join(OUT, path), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in cols})


# ---------------------------------------------------------------- FX rates (demo)
fx = {}
rate = Decimal("279.50")
day = date(2026, 7, 1)
while day <= date(2026, 12, 31):
    fx[day] = rate
    # gentle drift up in Aug-Oct, dip in late Nov -> gives both FX gains and losses
    drift = Decimal("0.06") if day < date(2026, 11, 10) else Decimal("-0.09")
    rate = (rate + drift + Decimal(rnd.uniform(-0.25, 0.25))).quantize(Decimal("0.01"))
    day += timedelta(days=1)

# ---------------------------------------------------------------- parties
vendors = [
    ("V-001", "Karachi Paper House", "PKR", 30),
    ("V-002", "Indus Office Supplies", "PKR", 30),
    ("V-003", "Sea Breeze Logistics", "PKR", 15),
    ("V-004", "Clifton IT Services", "PKR", 30),
    ("V-005", "Metro Packaging Co", "PKR", 30),
    ("V-006", "Lyari Print Works", "PKR", 15),
    ("V-007", "Saddar Electronics", "PKR", 30),
    ("V-008", "Gulshan Furniture Mart", "PKR", 30),
    ("V-009", "Korangi Steel Traders", "PKR", 30),
    ("V-010", "Defence Cleaning Services", "PKR", 15),
    ("V-011", "Port City Telecom", "PKR", 15),
    ("V-012", "Bluepeak Cloud Software LLC", "USD", 15),
]
customers = [
    ("C-001", "Aman Textiles", "PKR", 30), ("C-002", "Bahria Foods", "PKR", 30),
    ("C-003", "Crescent Pharma", "PKR", 30), ("C-004", "Delta Builders", "PKR", 30),
    ("C-005", "Eastern Motors", "PKR", 30), ("C-006", "Falcon Retail", "PKR", 30),
    ("C-007", "Green Valley Dairy", "PKR", 30), ("C-008", "Hilltop Garments", "PKR", 30),
    ("C-009", "Iqra Schools Network", "PKR", 30), ("C-010", "Jade Interiors", "PKR", 30),
    ("C-011", "Kite Media", "PKR", 30),
    ("C-012", "Orbit Trading LLC (UAE)", "USD", 45), ("C-013", "Maple Grove Distributors (Canada)", "USD", 45),
    ("C-014", "Harbor Lane Imports (USA)", "USD", 45), ("C-015", "Linden & Co (UK)", "USD", 45),
]


def iban(n, cur="PKR"):
    return f"PK{(n * 7) % 90 + 10:02d}DEMO{'USD' if cur == 'USD' else 'PKR'}{n:013d}"


vendor_rows, vmap = [], {}
for i, (pid, name, cur, terms) in enumerate(vendors, 1):
    r = dict(party_id=pid, type="vendor", name=name, tax_id=f"DEMO-NTN-{1000 + i}", iban=iban(100 + i, cur),
             currency=cur, terms_days=terms, approval_limit_pkr=str(APPROVAL_LIMIT), country="Pakistan" if cur == "PKR" else "USA")
    vendor_rows.append(r); vmap[pid] = r
cust_rows, cmap = [], {}
for i, (pid, name, cur, terms) in enumerate(customers, 1):
    r = dict(party_id=pid, type="customer", name=name, tax_id=f"DEMO-NTN-{2000 + i}", iban=iban(200 + i, cur),
             currency=cur, terms_days=terms, country="Pakistan" if cur == "PKR" else name.split("(")[-1].rstrip(")"))
    cust_rows.append(r); cmap[pid] = r

# ---------------------------------------------------------------- AR invoices
ar, bank_pkr, bank_usd = [], [], []
expected_matches, expected_flags = [], []
ar_no = 100


def new_ar(cust, sub, due, tax=True, note=""):
    global ar_no
    ar_no += 1
    c = cmap[cust]; cur = c["currency"]
    sub = money(sub, cur)
    tax_amt = money(sub * GST, cur) if (tax and cur == "PKR") else money(0, cur)
    issue = due - timedelta(days=c["terms_days"])
    inv = dict(invoice_no=f"FF-INV-{ar_no:04d}", direction="receivable", party_id=cust, party_name=c["name"],
               issue_date=issue.isoformat(), terms_days=c["terms_days"], due_date=due.isoformat(), currency=cur,
               subtotal=str(sub), tax_rate=str(GST if tax_amt else 0), tax_amount=str(tax_amt), total=str(sub + tax_amt),
               amount_paid_before_period=str(money(0, cur)), _paid=money(0, cur), _note=note)
    ar.append(inv)
    return inv


def bank_line(acct, when, desc, ref, amount, kind):
    line = dict(date=when, description=desc, reference=ref, amount=amount, _kind=kind)
    (bank_pkr if acct == "PKR" else bank_usd).append(line)
    return line


def pkr_sub():
    return rnd.randrange(40000, 600000, 500)


# (a) ordinary PKR receipts in November, some with invoice no in reference, some name-only
plain_customers = ["C-001", "C-005", "C-007", "C-008", "C-011", "C-003", "C-009", "C-002", "C-010", "C-004", "C-006"]
for k in range(24):
    cust = plain_customers[k % len(plain_customers)]
    due = nov_weekday(2, 28)
    inv = new_ar(cust, pkr_sub(), due)
    pay = not_sunday(min(PERIOD_END, max(PERIOD_START + timedelta(days=1), due + timedelta(days=rnd.randint(-4, 2)))))
    total = Decimal(inv["total"])
    with_ref = k % 3 != 2
    name = cmap[cust]["name"].upper()
    ln = bank_line("PKR", pay, f"IBFT CR {name}", inv["invoice_no"] if with_ref else f"PAYMENT {name.split()[0]}", total, "ar")
    inv["_paid"] += total
    ln["_exp"] = dict(status="matched", ids=[inv["invoice_no"]], rule="exact" if with_ref else "amount_party",
                      diff="0", diff_account="", note="")

# (b) combined payment: Bahria Foods pays 3 invoices in one transfer
combo = [new_ar("C-002", pkr_sub(), d(x)) for x in ("2026-11-06", "2026-11-12", "2026-11-17")]
tot = sum(Decimal(i["total"]) for i in combo)
ln = bank_line("PKR", d("2026-11-18"), "IBFT CR BAHRIA FOODS", "BULK PAYMENT NOV", tot, "ar")
for i in combo: i["_paid"] += Decimal(i["total"])
ln["_exp"] = dict(status="matched", ids=[i["invoice_no"] for i in combo], rule="one_to_many", diff="0", diff_account="",
                  note="One transfer settles 3 invoices (subset-sum)")
expected_flags.append(dict(case="combined_payment", agent="Reconciliation", entity="bank_line", entity_id="(see expected_matches)",
                           expected="Match 1 bank credit to 3 Bahria Foods invoices: " + ", ".join(i["invoice_no"] for i in combo),
                           reason="Customer paid several invoices with one transfer"))

# (c) two receipts with bank charges deducted
for cust, fee, due in (("C-005", Decimal("350"), "2026-11-10"), ("C-007", Decimal("450"), "2026-11-20")):
    inv = new_ar(cust, pkr_sub(), d(due))
    amt = Decimal(inv["total"]) - fee
    ln = bank_line("PKR", d(due) + timedelta(days=1), f"IBFT CR {cmap[cust]['name'].upper()}", inv["invoice_no"], amt, "ar")
    inv["_paid"] += Decimal(inv["total"])  # invoice is fully settled; fee posted to Bank Charges
    ln["_exp"] = dict(status="matched", ids=[inv["invoice_no"]], rule="tolerance", diff=str(-fee), diff_account="Bank Charges",
                      note=f"Received PKR {fee} less than invoice: bank charge within tolerance")
    expected_flags.append(dict(case="bank_charges", agent="Reconciliation", entity="invoice", entity_id=inv["invoice_no"],
                               expected=f"Matched as paid; post PKR {fee} to Bank Charges", reason="Short receipt within tolerance"))

# (d) withholding tax deducted by customer
inv = new_ar("C-004", 800000, d("2026-11-13"))
wht = money(Decimal(inv["subtotal"]) * WHT_RATE)
ln = bank_line("PKR", d("2026-11-16"), "IBFT CR DELTA BUILDERS", inv["invoice_no"] + " NET OF WHT", Decimal(inv["total"]) - wht, "ar")
inv["_paid"] += Decimal(inv["total"])
ln["_exp"] = dict(status="matched", ids=[inv["invoice_no"]], rule="llm_reasoning", diff=str(-wht), diff_account="Withholding Tax Receivable",
                  note=f"Customer withheld {WHT_RATE*100:.0f}% of subtotal (demo rate) = PKR {wht}")
expected_flags.append(dict(case="withholding_tax", agent="Reconciliation", entity="invoice", entity_id=inv["invoice_no"],
                           expected=f"Matched as paid; post PKR {wht} to Withholding Tax Receivable",
                           reason="Difference is beyond bank-charge tolerance but equals demo WHT on subtotal"))

# (e) overpayment
inv = new_ar("C-010", 210000, d("2026-11-19"))
ln = bank_line("PKR", d("2026-11-20"), "IBFT CR JADE INTERIORS", inv["invoice_no"], Decimal(inv["total"]) + 5000, "ar")
inv["_paid"] += Decimal(inv["total"])
ln["_exp"] = dict(status="matched", ids=[inv["invoice_no"]], rule="exact_with_overpayment", diff="5000", diff_account="Customer Credit (overpayment)",
                  note="Customer paid PKR 5,000 more than invoiced")
expected_flags.append(dict(case="overpayment", agent="Fraud Detection", entity="invoice", entity_id=inv["invoice_no"],
                           expected="Medium risk: rule 9 overpayment (+PKR 5,000); hold as customer credit", reason="Paid more than invoiced"))

# (f) overdue invoices across aging buckets (as of 30 Nov 2026)
overdue_plan = [("C-003", 12), ("C-009", 20), ("C-001", 27), ("C-003", 41), ("C-006", 55), ("C-009", 70), ("C-006", 84), ("C-003", 104)]
overdue = []
for cust, dpd in overdue_plan:
    overdue.append(new_ar(cust, pkr_sub(), AS_OF - timedelta(days=dpd)))
# partial payment in November (Falcon Retail pays half of its 55-day invoice)
p = overdue[4]
half = money(Decimal(p["total"]) / 2)
ln = bank_line("PKR", d("2026-11-24"), "IBFT CR FALCON RETAIL", p["invoice_no"] + " PART", half, "ar")
p["_paid"] += half
ln["_exp"] = dict(status="partially_matched", ids=[p["invoice_no"]], rule="partial", diff="0", diff_account="",
                  note=f"Part payment; balance PKR {Decimal(p['total']) - half} still overdue")
expected_flags.append(dict(case="partial_payment", agent="Reconciliation", entity="invoice", entity_id=p["invoice_no"],
                           expected="Status partially_paid; remains overdue for the balance", reason="Customer paid 50%"))
# partial payment before the period (Iqra Schools paid 40% in September)
q = overdue[5]
pre = money(Decimal(q["total"]) * Decimal("0.4"))
q["amount_paid_before_period"] = str(pre); q["_paid"] += pre
expected_flags.append(dict(case="partial_payment_prior", agent="Reporting", entity="invoice", entity_id=q["invoice_no"],
                           expected=f"Balance due PKR {Decimal(q['total']) - pre}; aging bucket 61-90", reason="40% paid before November"))

# (g) current (not yet due) PKR invoices issued in November
for cust in ("C-001", "C-002", "C-005", "C-007", "C-008", "C-011"):
    new_ar(cust, pkr_sub(), date(2026, 11, rnd.randint(5, 28)) + timedelta(days=30))

# (h) USD invoices: 4 paid in November into the USD account, 1 current, 1 overdue
usd_plan = [("C-012", 4200, "2026-11-04", 1), ("C-013", 6850, "2026-11-09", 0), ("C-014", 3100, "2026-11-23", 2),
            ("C-015", 9400, "2026-11-25", 1), ("C-013", 5200, "2026-12-20", None), ("C-014", 2750, "2026-11-11", None)]
usd_invoices = []
for cust, amt, due, lag in usd_plan:
    inv = new_ar(cust, amt, d(due))
    usd_invoices.append(inv)
    if lag is None:
        continue
    pay = not_sunday(d(due) + timedelta(days=lag))
    total = Decimal(inv["total"])
    ln = bank_line("USD", pay, f"INWARD SWIFT {cmap[cust]['name'].upper()}", inv["invoice_no"], total, "ar")
    inv["_paid"] += total
    book, settle = fx[d(inv["issue_date"])], fx[pay]
    gl = money((settle - book) * total)
    inv["_fx"] = (book, settle, gl)
    ln["_exp"] = dict(status="matched", ids=[inv["invoice_no"]], rule="exact", diff="0",
                      diff_account="FX Gain" if gl > 0 else "FX Loss",
                      note=f"Booked at {book}, settled at {settle}: FX {'gain' if gl > 0 else 'loss'} PKR {abs(gl)}")
    bank_line("USD", pay, "INWARD REMITTANCE CHARGES", "", Decimal("-15.00"), "fee")["_exp"] = dict(
        status="unmatched", ids=[], rule="none", diff="-15.00", diff_account="Bank Charges", note="Bank fee, no invoice: propose new entry")

for i in ar:
    i["issue_date"] = i["issue_date"]
for inv in ar:
    if inv["currency"] == "USD":
        inv["fx_rate_issue_date"] = str(fx[d(inv["issue_date"])])

# ---------------------------------------------------------------- AP invoices
ap = []
ap_no = {}


def new_ap(vid, sub, issue, tax=True, inv_no=None, party_name=None, note=""):
    v = vmap.get(vid)
    cur = v["currency"] if v else "PKR"
    terms = v["terms_days"] if v else 30
    sub = money(sub, cur)
    tax_amt = money(sub * GST, cur) if (tax and cur == "PKR") else money(0, cur)
    if inv_no is None:
        ap_no[vid] = ap_no.get(vid, 0) + 1
        inv_no = f"{vid.replace('V-', 'B')}-{2600 + ap_no[vid] * 7}"
    inv = dict(invoice_no=inv_no, direction="payable", party_id=vid if v else "", party_name=party_name or v["name"],
               issue_date=issue.isoformat(), terms_days=terms, due_date=(issue + timedelta(days=terms)).isoformat(), currency=cur,
               subtotal=str(sub), tax_rate=str(GST if tax_amt else 0), tax_amount=str(tax_amt), total=str(sub + tax_amt),
               vendor_iban_on_invoice=v["iban"] if v else "PK99DEMOPKR9999999999999", amount_paid_before_period=str(money(0, cur)),
               _paid=money(0, cur), _note=note)
    ap.append(inv)
    return inv


def pay_ap(inv, when, ref_with_no=True, exp=None):
    total = Decimal(inv["total"])
    cur = inv["currency"]
    ref = inv["invoice_no"] if ref_with_no else "VENDOR PAYMENT"
    ln = bank_line(cur, when, f"IBFT DR {inv['party_name'].upper()}", ref, -total, "ap")
    inv["_paid"] += total
    ln["_exp"] = exp or dict(status="matched", ids=[inv["invoice_no"]], rule="exact" if ref_with_no else "amount_party",
                             diff="0", diff_account="", note="")
    return ln


# ordinary vendor bills, paid in November
ordinary_vendors = ["V-001", "V-002", "V-003", "V-005", "V-006", "V-008", "V-011", "V-001", "V-002", "V-003", "V-005", "V-006",
                    "V-008", "V-011", "V-007", "V-002", "V-003", "V-001", "V-006", "V-011"]
for k, vid in enumerate(ordinary_vendors):
    terms = vmap[vid]["terms_days"]
    due = nov_weekday(3, 27)
    inv = new_ap(vid, rnd.randrange(15000, 350000, 250), due - timedelta(days=terms))
    pay_ap(inv, not_sunday(min(PERIOD_END, due + timedelta(days=rnd.randint(-3, 1)))), ref_with_no=(k % 4 != 3))
# V-007 SL-1042 (original; the PDF copy is the planted duplicate)
sl = new_ap("V-007", 100000, d("2026-11-03"), inv_no="SL-1042")
# V-004 normal pattern + outlier
for iss in ("2026-08-20", "2026-09-19", "2026-10-02"):
    inv = new_ap("V-004", rnd.randrange(45000, 56000, 500), d(iss))
    inv["amount_paid_before_period"] = inv["total"]; inv["_paid"] = Decimal(inv["total"])
inv = new_ap("V-004", rnd.randrange(45000, 56000, 500), d("2026-10-21"))
pay_ap(inv, d("2026-11-20"))
outlier = new_ap("V-004", 620000, d("2026-11-12"))
expected_flags.append(dict(case="outlier_amount", agent="Fraud Detection", entity="invoice", entity_id=outlier["invoice_no"],
                           expected="Medium risk: rule 3 outlier (PKR 731,600 vs usual ~PKR 60,000)",
                           reason="Amount far above this vendor's history"))
# threshold splitting
ts = [new_ap("V-009", 411000, d("2026-11-05")), new_ap("V-009", 419000, d("2026-11-14"))]
expected_flags.append(dict(case="threshold_splitting", agent="Fraud Detection", entity="invoice",
                           entity_id="; ".join(i["invoice_no"] for i in ts),
                           expected="Medium risk: rule 5 (two bills at 97% and 99% of PKR 500,000 approval limit in one month)",
                           reason="Possible splitting to avoid approval"))
pay_ap(ts[0], d("2026-11-26"))
# round number, no tax
rn = new_ap("V-010", 300000, d("2026-11-10"), tax=False)
expected_flags.append(dict(case="round_number_no_tax", agent="Fraud Detection", entity="invoice", entity_id=rn["invoice_no"],
                           expected="Low risk: rule 6 (PKR 300,000 exactly, no tax line)", reason="Round amount with no tax"))
# unknown vendor
uk = new_ap("V-XXX", 185000, d("2026-11-18"), inv_no="RFC-0091", party_name="Rapid Fix Contractors")
expected_flags.append(dict(case="unknown_vendor", agent="Fraud Detection", entity="invoice", entity_id="RFC-0091",
                           expected="Medium risk: rule 4 (vendor not in vendor master)", reason="Possible ghost vendor"))
# weekend payment (Sunday 22 Nov)
wk = new_ap("V-005", 96000, d("2026-10-24"))
pay_ap(wk, d("2026-11-22"))
expected_flags.append(dict(case="weekend_payment", agent="Fraud Detection", entity="invoice", entity_id=wk["invoice_no"],
                           expected="Low risk: rule 7 (payment on Sunday 22 Nov 2026)", reason="Timing anomaly"))
# USD software bills (paid from USD account)
for iss, amt, lag in (("2026-10-20", 1450, 0), ("2026-11-05", 1450, 1)):
    inv = new_ap("V-012", amt, d(iss))
    pay = not_sunday(d(inv["due_date"]) + timedelta(days=lag))
    ln = pay_ap(inv, pay)
    book, settle = fx[d(inv["issue_date"])], fx[pay]
    gl = money((book - settle) * Decimal(inv["total"]))  # payable: paying at a higher rate is a loss
    inv["_fx"] = (book, settle, gl)
    ln["_exp"]["diff_account"] = "FX Gain" if gl > 0 else "FX Loss"
    ln["_exp"]["note"] = f"Booked at {book}, paid at {settle}: FX {'gain' if gl > 0 else 'loss'} PKR {abs(gl)}"
# a few open (unpaid, not yet due) PKR bills
for vid in ("V-001", "V-003", "V-008", "V-011"):
    new_ap(vid, rnd.randrange(20000, 250000, 250), date(2026, 11, rnd.randint(16, 28)))

# ---------------------------------------------------------------- unrecorded bank items
for when, desc, amt, acct, note in (
        (d("2026-11-02"), "STANDING ORDER RENT NOV-26", Decimal("-250000"), "Rent Expense", "Rent auto-debit, no invoice"),
        (d("2026-11-30"), "PROFIT CREDITED", Decimal("18450"), "Bank Profit / Interest Income", "Profit on balance, no invoice"),
        (d("2026-11-30"), "SMS ALERT & SERVICE CHARGES", Decimal("-1250"), "Bank Charges", "Bank fee, no invoice")):
    bank_line("PKR", when, desc, "", amt, "unrecorded")["_exp"] = dict(
        status="unmatched", ids=[], rule="none", diff=str(amt), diff_account=acct, note=note + ": propose new ledger entry")
bank_line("USD", d("2026-11-30"), "MONTHLY ACCOUNT MAINTENANCE FEE", "", Decimal("-25.00"), "fee")["_exp"] = dict(
    status="unmatched", ids=[], rule="none", diff="-25.00", diff_account="Bank Charges", note="Bank fee, no invoice: propose new ledger entry")
for kind_rows in (bank_pkr, bank_usd):
    for ln in kind_rows:
        if ln["_kind"] == "unrecorded":
            expected_flags.append(dict(case="unrecorded_transaction", agent="Reconciliation", entity="bank_line", entity_id="(see expected_matches)",
                                       expected=f"Unmatched; propose entry to {ln['_exp']['diff_account']}", reason=ln["description"]))

# ---------------------------------------------------------------- write bank statements
def finalize_bank(lines, acct, opening):
    lines.sort(key=lambda x: (x["date"], x["amount"] < 0))
    bal, rows = opening, []
    for n, ln in enumerate(lines, 1):
        bal += ln["amount"]
        lid = f"{acct}-{n:03d}"
        rows.append(dict(line_id=lid, date=ln["date"].isoformat(), description=ln["description"], reference=ln["reference"],
                         debit=str(-ln["amount"]) if ln["amount"] < 0 else "", credit=str(ln["amount"]) if ln["amount"] > 0 else "",
                         balance=str(bal), currency=acct))
        e = ln["_exp"]
        expected_matches.append(dict(bank_line_id=lid, account=acct, date=ln["date"].isoformat(), amount=str(ln["amount"]),
                                     expected_status=e["status"], invoice_nos="; ".join(e["ids"]), expected_rule=e["rule"],
                                     difference=e["diff"], post_difference_to=e["diff_account"], note=e["note"]))
        ln["line_id"] = lid
    return rows, bal


pkr_rows, close_pkr = finalize_bank(bank_pkr, "PKR", OPEN_PKR)
usd_rows, close_usd = finalize_bank(bank_usd, "USD", OPEN_USD)
bank_cols = ["line_id", "date", "description", "reference", "debit", "credit", "balance", "currency"]
write_csv("bank_statement_pkr.csv", pkr_rows, bank_cols)
write_csv("bank_statement_usd.csv", usd_rows, bank_cols)
for ln in bank_pkr + bank_usd:
    if ln["date"].weekday() == 6:
        for f in expected_flags:
            if f["case"] == "weekend_payment":
                f["entity_id"] += f" (bank line {ln['line_id']})"

# ---------------------------------------------------------------- write masters, invoices, fx
write_csv("vendors.csv", vendor_rows, ["party_id", "type", "name", "tax_id", "iban", "currency", "terms_days", "approval_limit_pkr", "country"])
write_csv("customers.csv", cust_rows, ["party_id", "type", "name", "tax_id", "iban", "currency", "terms_days", "country"])
inv_cols = ["invoice_no", "party_id", "party_name", "issue_date", "terms_days", "due_date", "currency", "subtotal", "tax_rate",
            "tax_amount", "total", "amount_paid_before_period"]
ar.sort(key=lambda x: x["invoice_no"]); ap.sort(key=lambda x: (x["issue_date"], x["invoice_no"]))
write_csv("ar_invoices.csv", ar, inv_cols)
write_csv("ap_invoices.csv", ap, inv_cols + ["vendor_iban_on_invoice"])
write_csv("fx_rates.csv", [dict(date=k.isoformat(), from_currency="USD", to_currency="PKR", rate=str(v)) for k, v in sorted(fx.items())],
          ["date", "from_currency", "to_currency", "rate"])

# ---------------------------------------------------------------- answer key: invoice status + aging
def bucket(dpd):
    if dpd <= 0: return "Current"
    if dpd <= 30: return "1-30"
    if dpd <= 60: return "31-60"
    if dpd <= 90: return "61-90"
    return "90+"


status_rows = []
for inv in ar + ap:
    total, paid = Decimal(inv["total"]), inv["_paid"]
    bal = total - paid
    dpd = (AS_OF - d(inv["due_date"])).days
    if bal <= 0: st = "paid"
    elif paid > 0 and dpd > 0: st = "partially_paid (overdue)"
    elif paid > 0: st = "partially_paid"
    elif dpd > 0: st = "overdue"
    else: st = "open"
    fxi = inv.get("_fx")
    status_rows.append(dict(invoice_no=inv["invoice_no"], direction=inv["direction"], party_id=inv["party_id"], currency=inv["currency"],
                            total=str(total), paid_to_date=str(paid), balance_due=str(max(bal, Decimal(0))), due_date=inv["due_date"],
                            days_past_due=str(max(dpd, 0)) if bal > 0 else "0", aging_bucket=bucket(dpd) if bal > 0 else "",
                            expected_status=st, fx_booking_rate=str(fxi[0]) if fxi else "", fx_settlement_rate=str(fxi[1]) if fxi else "",
                            fx_gain_loss_pkr=str(fxi[2]) if fxi else ""))
write_csv("answer_key/expected_invoice_status.csv", status_rows, list(status_rows[0].keys()))
write_csv("answer_key/expected_matches.csv", expected_matches, list(expected_matches[0].keys()))

# ---------------------------------------------------------------- PDFs (5 vendor bills for live extraction)
def draw_invoice(fn, v_name, v_tax, v_iban, inv_no, issue, terms, cur, lines, tax_rate, stated_tax=None, note=""):
    sub = sum(money(q * p, cur) for _, q, p in lines)
    tax = money(sub * tax_rate, cur) if stated_tax is None else money(stated_tax, cur)
    total = sub + tax
    c = canvas.Canvas(os.path.join(OUT, "ap_invoices_pdf", fn), pagesize=A4)
    W, H = A4
    c.setFont("Helvetica-Bold", 18); c.drawString(50, H - 60, v_name)
    c.setFont("Helvetica", 9); c.drawString(50, H - 76, f"Tax ID: {v_tax}    (demo data - fictional company)")
    c.setFont("Helvetica-Bold", 22); c.drawRightString(W - 50, H - 60, "INVOICE")
    c.setFont("Helvetica", 10)
    y = H - 120
    for k, val in (("Invoice No:", inv_no), ("Invoice Date:", issue.isoformat()), ("Payment Terms:", f"Net {terms}"),
                   ("Due Date:", (issue + timedelta(days=terms)).isoformat()), ("Currency:", cur)):
        c.drawString(W - 250, y, k); c.drawRightString(W - 50, y, val); y -= 15
    c.drawString(50, H - 120, "Bill To:"); c.setFont("Helvetica-Bold", 10); c.drawString(50, H - 135, COMPANY)
    c.setFont("Helvetica", 10); c.drawString(50, H - 150, "Karachi, Pakistan")
    y = H - 230
    c.setFont("Helvetica-Bold", 10)
    for x, t in ((50, "Description"), (330, "Qty"), (400, "Unit price"), (W - 50, "Amount")):
        (c.drawRightString if x == W - 50 else c.drawString)(x, y, t)
    c.line(50, y - 5, W - 50, y - 5); c.setFont("Helvetica", 10); y -= 22
    for desc, q, p in lines:
        c.drawString(50, y, desc); c.drawString(330, y, str(q)); c.drawString(400, y, f"{p:,.2f}")
        c.drawRightString(W - 50, y, f"{money(q * p, cur):,.2f}"); y -= 18
    c.line(300, y, W - 50, y); y -= 18
    for k, val in (("Subtotal", sub), (f"Sales tax ({tax_rate * 100:.0f}%)" if tax_rate else "Sales tax", tax), ("TOTAL DUE", total)):
        c.setFont("Helvetica-Bold" if k == "TOTAL DUE" else "Helvetica", 11)
        c.drawString(330, y, k); c.drawRightString(W - 50, y, f"{cur} {val:,.2f}"); y -= 18
    y -= 30
    c.setFont("Helvetica-Bold", 10); c.drawString(50, y, "Payment details")
    c.setFont("Helvetica", 10); c.drawString(50, y - 15, f"Account title: {v_name}"); c.drawString(50, y - 30, f"IBAN: {v_iban}")
    if note:
        c.setFont("Helvetica-Oblique", 9); c.drawString(50, y - 50, note)
    c.setFont("Helvetica", 8); c.drawString(50, 40, "FinanceFlow hackathon sample document. Not a real invoice.")
    c.save()
    return dict(file=fn, invoice_no=inv_no, vendor=v_name, issue_date=issue.isoformat(), terms_days=terms,
                due_date=(issue + timedelta(days=terms)).isoformat(), currency=cur, subtotal=str(sub), tax_amount=str(tax),
                total=str(total), iban=v_iban, lines=[dict(description=a, qty=q, unit_price=str(p)) for a, q, p in lines])


pdfs = []
v = vmap["V-002"]
pdfs.append((draw_invoice("01_indus_office_supplies.pdf", v["name"], v["tax_id"], v["iban"], "B002-2650", d("2026-11-21"), 30, "PKR",
                          [("A4 copy paper (box of 5 reams)", 20, Decimal("6500")), ("Toner cartridge 85A", 6, Decimal("9800"))], GST),
             "Clean invoice: all checks pass", []))
v = vmap["V-005"]
pdfs.append((draw_invoice("02_metro_packaging.pdf", v["name"], v["tax_id"], v["iban"], "B005-2650", d("2026-11-24"), 30, "PKR",
                          [("Corrugated cartons 18x12x10", 1500, Decimal("85")), ("Packing tape 2in", 200, Decimal("140")),
                           ("Bubble wrap roll 50m", 25, Decimal("2200")), ("Pallet wrap film", 40, Decimal("1650"))], GST),
             "Clean invoice with several line items", []))
v = vmap["V-008"]
bad = draw_invoice("03_gulshan_furniture.pdf", v["name"], v["tax_id"], v["iban"], "B008-2650", d("2026-11-25"), 30, "PKR",
                   [("Office chair ergonomic", 8, Decimal("24500")), ("Meeting table 8-seater", 1, Decimal("96000"))], GST,
                   stated_tax=Decimal("51840"))
pdfs.append((bad, "Tax math wrong: stated tax 51,840 but 18% of 292,000 = 52,560 (difference 720)", ["tax_mismatch"]))
expected_flags.append(dict(case="tax_mismatch", agent="Invoice + Fraud Detection", entity="invoice", entity_id="B008-2650 (PDF 03)",
                           expected="needs_review; rule 10 tax mismatch (stated 51,840 vs expected 52,560)", reason="Tax amount wrong"))
v = vmap["V-012"]
pdfs.append((draw_invoice("04_bluepeak_cloud_usd.pdf", v["name"], v["tax_id"], v["iban"], "B012-2650", d("2026-11-26"), 15, "USD",
                          [("Team plan - 25 seats, Dec 2026", 25, Decimal("48.00")), ("Storage add-on 1TB", 1, Decimal("250.00"))],
                          Decimal("0")),
             "Clean USD invoice (no Pakistani sales tax)", []))
v = vmap["V-007"]
dup = draw_invoice("05_saddar_electronics_DUPLICATE.pdf", v["name"], v["tax_id"], "PK47DEMOPKR0000000777999", "SL-1042", d("2026-11-09"), 30, "PKR",
                   [("Supply of electronic items as per order", 1, Decimal(sl["subtotal"]))], GST,
                   note="Please note our NEW bank account details above.")
pdfs.append((dup, "Duplicate of SL-1042 already in ap_invoices.csv, AND bank IBAN differs from vendor master",
             ["duplicate_invoice", "bank_detail_change"]))
expected_flags.append(dict(case="duplicate_invoice + bank_detail_change", agent="Fraud Detection", entity="invoice",
                           entity_id="SL-1042 (PDF 05)", expected="HIGH risk (80): rule 1 duplicate + rule 2 IBAN changed; recommend payment hold",
                           reason=f"Same vendor + invoice no. as CSV row dated 2026-11-03; IBAN on PDF PK47DEMOPKR0000000777999 vs master {vmap['V-007']['iban']}"))
with open(os.path.join(OUT, "answer_key", "expected_pdf_extraction.json"), "w", encoding="utf-8") as f:
    json.dump([dict(**p, expected_checks_note=n, expected_flags=fl) for p, n, fl in pdfs], f, indent=2)

write_csv("answer_key/expected_flags.csv", expected_flags, ["case", "agent", "entity", "entity_id", "expected", "reason"])

# ---------------------------------------------------------------- summary for README
def bucket_totals(direction):
    out = {}
    for r in status_rows:
        if r["direction"] == direction and r["aging_bucket"]:
            key = (r["currency"], r["aging_bucket"])
            out[key] = out.get(key, Decimal(0)) + Decimal(r["balance_due"])
    return out


summary = dict(
    company=COMPANY, period=f"{PERIOD_START} to {PERIOD_END}", as_of=AS_OF.isoformat(),
    pkr_bank=dict(opening=str(OPEN_PKR), closing=str(close_pkr), lines=len(pkr_rows)),
    usd_bank=dict(opening=str(OPEN_USD), closing=str(close_usd), lines=len(usd_rows)),
    counts=dict(vendors=len(vendor_rows), customers=len(cust_rows), ar_invoices=len(ar), ap_invoices=len(ap), pdf_invoices=len(pdfs),
                ar_usd=sum(1 for i in ar if i["currency"] == "USD"),
                ar_overdue=sum(1 for r in status_rows if r["direction"] == "receivable" and "overdue" in r["expected_status"]),
                matched=sum(1 for m in expected_matches if m["expected_status"] == "matched"),
                partially_matched=sum(1 for m in expected_matches if m["expected_status"] == "partially_matched"),
                unmatched=sum(1 for m in expected_matches if m["expected_status"] == "unmatched")),
    ar_aging={f"{k[0]} {k[1]}": str(v) for k, v in sorted(bucket_totals("receivable").items())},
    fx_cases=[dict(invoice_no=r["invoice_no"], direction=r["direction"], fx_gain_loss_pkr=r["fx_gain_loss_pkr"])
              for r in status_rows if r["fx_gain_loss_pkr"]],
    demo_parameters=dict(sales_tax_rate=str(GST), withholding_tax_rate=str(WHT_RATE), approval_limit_pkr=str(APPROVAL_LIMIT),
                         reconciliation_tolerance_pkr=str(TOL_PKR)),
)
with open(os.path.join(OUT, "answer_key", "expected_summary.json"), "w", encoding="utf-8") as f:
    json.dump(summary, f, indent=2)
print(json.dumps(summary, indent=2))
