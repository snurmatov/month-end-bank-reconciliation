"""Create a synthetic December 2026 bank statement and cash ledger for Polder Seeds B.V.

The two files agree except for the items a real month-end reconciliation has to find:
timing differences, bank-only items, a mistyped amount, a duplicate posting, a missing
reference and two supplier batch payments. Run: python scripts/generate_data.py
"""
import csv
import random
from datetime import date, timedelta
from pathlib import Path

random.seed(7)
DATA = Path(__file__).resolve().parent.parent / "data"
DATA.mkdir(exist_ok=True)
OPENING = 1_420_000.00

CUSTOMERS = ["Westland Glasshouse Growers B.V.", "Almeria Horticola S.A.", "Rhein Gemusebau GmbH",
             "Nordic Veg AB", "Brabant Kwekerij B.V.", "Tashkent Agro LLC", "Pole Ogrodnicze Sp. z o.o.",
             "Bayern Saatgut GmbH", "Murcia Fresh S.L.", "Holland Fresh Growers B.V.",
             "Almaty Greenhouse LLP", "Vlaamse Tuinbouw NV", "Swiss Gemuse AG"]
SUPPLIERS = ["Zeeland Seed Growers", "Noord-Holland Teelt B.V.", "PackPro Benelux B.V.",
             "Rotterdam Freight B.V.", "Kenya Highland Seeds Ltd", "Naktuinbouw", "Lombardia Sementi S.r.l.",
             "DHL Freight Netherlands", "Eneco Zakelijk", "KPN Zakelijk", "Brabant Lab Services",
             "Agrotech Machines B.V."]


def business_days(year, month):
    d = date(year, month, 1)
    while d.month == month:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


DAYS = [d for d in business_days(2026, 12) if d <= date(2026, 12, 31)]
bank, gl = [], []          # rows: date, description, reference, amount (+ in, - out)


def amt(lo, hi):
    return round(random.uniform(lo, hi), 2)


def both(d, bank_desc, gl_desc, ref, amount, gl_lag=0, batch=""):
    bank.append([d, bank_desc, ref, amount])
    gl.append([d + timedelta(days=gl_lag), gl_desc, ref, amount, batch])


# 1. Customer receipts: 38 matched on reference, 3 where the customer left the reference out
for i in range(41):
    d = random.choice(DAYS[:-1])
    cust = random.choice(CUSTOMERS)
    ref = f"INV-26-{1001 + i}"
    a = amt(4_000, 95_000)
    bank_ref = "" if i in (5, 17, 29) else ref
    bank.append([d, f"SEPA credit transfer {cust}", bank_ref, a])
    gl.append([d + timedelta(days=random.choice([0, 0, 1])), f"Receipt {cust}", ref, a, ""])

# 2. Individual supplier payments, 18 matched on reference
for i in range(18):
    d = random.choice(DAYS[:-2])
    sup = random.choice(SUPPLIERS)
    ref = f"PAY-{3001 + i}"
    both(d, f"SEPA payment {sup}", f"Payment {sup}", ref, -amt(1_500, 60_000))

# 3. Two supplier batch runs: one bank line per batch, one ledger line per invoice
for batch, d, n in [("BATCH-1215", date(2026, 12, 15), 8), ("BATCH-1229", date(2026, 12, 29), 6)]:
    total = 0.0
    for j in range(n):
        sup = random.choice(SUPPLIERS)
        a = -amt(2_000, 40_000)
        total += a
        gl.append([d, f"Payment {sup}", f"{batch}-{j + 1:02d}", a, batch])
    bank.append([d, f"SEPA batch payment {batch} ({n} items)", batch, round(total, 2)])

# 4. Fixed monthly items
both(date(2026, 12, 1), "Rent December, Venlo warehouse", "Rent December", "RENT-2612", -85_000.00)
both(date(2026, 12, 24), "Salaries December", "Net payroll December", "PAYROLL-2612", -431_250.00)
both(date(2026, 12, 30), "Belastingdienst loonheffing", "Payroll taxes November", "LH-2611", -262_400.00)
both(date(2026, 12, 18), "Belastingdienst vennootschapsbelasting", "Corporate income tax instalment", "VPB-2612", -70_000.00)

# 5. Items the reconciliation must find
# 5a. Mistyped amount: bank paid 12,450.00, ledger posted 12,540.00
bank.append([date(2026, 12, 10), "SEPA payment Agrotech Machines B.V.", "PAY-3050", -12_450.00])
gl.append([date(2026, 12, 10), "Payment Agrotech Machines B.V.", "PAY-3050", -12_540.00, ""])
# 5b. Duplicate posting in the ledger: paid once, booked twice
both(date(2026, 12, 9), "SEPA payment Brabant Lab Services", "Payment Brabant Lab Services", "PAY-3060", -6_380.00)
gl.append([date(2026, 12, 11), "Payment Brabant Lab Services", "PAY-3060", -6_380.00, ""])
# 5c. Bank-only items not yet booked
bank.append([date(2026, 12, 15), "Incasso LeasePlan Nederland car lease", "DD-LP-1226", -4_812.00])
bank.append([date(2026, 12, 22), "SEPA credit transfer unknown remitter", "", 8_420.00])
bank.append([date(2026, 12, 31), "Rente december", "INT-2612", 312.55])
bank.append([date(2026, 12, 31), "Kosten zakelijk betalen december", "FEE-2612", -186.40])
# 5d. Ledger-only items (timing): deposit in transit and two payments not yet cleared
gl.append([date(2026, 12, 31), "Receipt Bayern Saatgut GmbH", "INV-26-1090", 45_300.00, ""])
gl.append([date(2026, 12, 31), "Payment Zeeland Seed Growers", "PAY-3070", -18_750.00, ""])
gl.append([date(2026, 12, 31), "Payment Rotterdam Freight B.V.", "PAY-3071", -9_960.00, ""])

bank.sort(key=lambda r: r[0])
gl.sort(key=lambda r: r[0])

with open(DATA / "bank_statement_2026-12.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["bank_id", "booking_date", "description", "reference", "amount_eur", "balance_eur"])
    bal = OPENING
    for i, (d, desc, ref, a) in enumerate(bank, 1):
        bal = round(bal + a, 2)
        w.writerow([f"B{i:03d}", d.isoformat(), desc, ref, f"{a:.2f}", f"{bal:.2f}"])

with open(DATA / "gl_cash_ledger_2026-12.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["gl_id", "posting_date", "account", "description", "reference", "batch_id", "amount_eur"])
    for i, (d, desc, ref, a, batch) in enumerate(gl, 1):
        w.writerow([f"G{i:03d}", d.isoformat(), "1100 Rabobank EUR", desc, ref, batch, f"{a:.2f}"])

with open(DATA / "opening_balances.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["item", "amount_eur"])
    w.writerow(["bank_balance_30_nov_2026", f"{OPENING:.2f}"])
    w.writerow(["ledger_balance_30_nov_2026", f"{OPENING:.2f}"])

print(f"{len(bank)} bank lines, {len(gl)} ledger lines written to {DATA}")
