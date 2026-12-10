"""Month-end bank reconciliation: bank statement against the cash ledger.

Matching runs in four passes, from the strictest rule to the loosest:
  1. reference and amount agree (one-to-one)
  2. a bank batch line equals the sum of the ledger payments carrying that batch id (one-to-many)
  3. amount agrees and dates are within 3 days, with exactly one candidate on each side
  4. reference agrees but amount differs by up to 2%: flagged as a posting error, never cleared silently
Whatever is left is classified (timing difference, bank charge, unrecorded direct debit, duplicate
posting, unidentified receipt), turned into proposed journals, and summarised in a reconciliation
statement that must balance to zero.

Run: python reconcile.py [--data data] [--out output]
"""
import argparse
from pathlib import Path

import pandas as pd
from openpyxl.styles import Font

DATE_WINDOW_DAYS = 3
NEAR_MATCH_TOLERANCE = 0.02

BANK_RULES = [  # (keyword in description, category, offset account for the journal)
    (("kosten", "fee", "charge"), "Bank charges not yet booked", "6810 Bank charges"),
    (("rente", "interest"), "Bank interest not yet booked", "8410 Interest income"),
    (("incasso", "direct debit"), "Direct debit not yet booked", "6420 Car lease"),
]


def load(data_dir: Path):
    bank = pd.read_csv(data_dir / "bank_statement_2026-12.csv", parse_dates=["booking_date"],
                       dtype={"reference": str}).fillna({"reference": ""})
    gl = pd.read_csv(data_dir / "gl_cash_ledger_2026-12.csv", parse_dates=["posting_date"],
                     dtype={"reference": str, "batch_id": str}).fillna({"reference": "", "batch_id": ""})
    opening = pd.read_csv(data_dir / "opening_balances.csv").set_index("item")["amount_eur"]
    bank["amount_eur"] = bank["amount_eur"].round(2)
    gl["amount_eur"] = gl["amount_eur"].round(2)
    return bank, gl, opening


def match(bank: pd.DataFrame, gl: pd.DataFrame):
    """Return a list of matches; each match is a dict of bank ids, ledger ids, rule and difference."""
    matches = []
    used_b, used_g = set(), set()

    def add(b_ids, g_ids, rule, diff=0.0):
        matches.append({"bank_ids": list(b_ids), "gl_ids": list(g_ids), "rule": rule, "difference": round(diff, 2)})
        used_b.update(b_ids)
        used_g.update(g_ids)

    # Pass 1: reference + amount, one-to-one (the occurrence number stops a duplicate matching twice)
    b = bank[bank["reference"] != ""].copy()
    g = gl[gl["reference"] != ""].copy()
    b["occ"] = b.groupby(["reference", "amount_eur"]).cumcount()
    g["occ"] = g.groupby(["reference", "amount_eur"]).cumcount()
    for _, r in b.merge(g, on=["reference", "amount_eur", "occ"]).iterrows():
        add([r["bank_id"]], [r["gl_id"]], "1 Reference and amount")

    # Pass 2: batch payments, one bank line to many ledger lines
    for _, r in bank[~bank["bank_id"].isin(used_b) & (bank["reference"] != "")].iterrows():
        lines = gl[(gl["batch_id"] == r["reference"]) & ~gl["gl_id"].isin(used_g)]
        if len(lines) > 1 and round(lines["amount_eur"].sum(), 2) == r["amount_eur"]:
            add([r["bank_id"]], lines["gl_id"], "2 Batch total")

    # Pass 3: amount + date window, only where the pairing is unambiguous
    free_b = bank[~bank["bank_id"].isin(used_b)]
    free_g = gl[~gl["gl_id"].isin(used_g)]
    for _, r in free_b.iterrows():
        cands = free_g[(free_g["amount_eur"] == r["amount_eur"])
                       & ((free_g["posting_date"] - r["booking_date"]).abs().dt.days <= DATE_WINDOW_DAYS)
                       & ~free_g["gl_id"].isin(used_g)]
        if len(cands) != 1:
            continue
        g_row = cands.iloc[0]
        back = free_b[(free_b["amount_eur"] == g_row["amount_eur"])
                      & ((free_b["booking_date"] - g_row["posting_date"]).abs().dt.days <= DATE_WINDOW_DAYS)
                      & ~free_b["bank_id"].isin(used_b)]
        if len(back) == 1:
            add([r["bank_id"]], [g_row["gl_id"]], "3 Amount and date window")

    # Pass 4: same reference, small amount difference -> posting error (kept open for correction)
    errors = []
    free_b = bank[~bank["bank_id"].isin(used_b) & (bank["reference"] != "")]
    free_g = gl[~gl["gl_id"].isin(used_g)]
    for _, r in free_b.iterrows():
        cands = free_g[free_g["reference"] == r["reference"]]
        for _, c in cands.iterrows():
            diff = r["amount_eur"] - c["amount_eur"]
            if diff != 0 and abs(diff) <= NEAR_MATCH_TOLERANCE * abs(r["amount_eur"]):
                errors.append({"bank_id": r["bank_id"], "gl_id": c["gl_id"], "reference": r["reference"],
                               "bank_amount": r["amount_eur"], "gl_amount": c["amount_eur"], "difference": round(diff, 2)})
                add([r["bank_id"]], [c["gl_id"]], "4 Posting error (corrected by journal)", diff)
                break
    return matches, pd.DataFrame(errors)


def classify(bank, gl, matches):
    used_b = {i for m in matches for i in m["bank_ids"]}
    used_g = {i for m in matches for i in m["gl_ids"]}
    open_b = bank[~bank["bank_id"].isin(used_b)].copy()
    open_g = gl[~gl["gl_id"].isin(used_g)].copy()

    def bank_cat(r):
        text = r["description"].lower()
        for words, cat, acct in BANK_RULES:
            if any(w in text for w in words):
                return cat, acct
        if r["amount_eur"] > 0:
            return "Unidentified receipt", "1190 Suspense account"
        return "Unexplained payment: investigate", "1190 Suspense account"

    open_b[["category", "offset_account"]] = open_b.apply(lambda r: pd.Series(bank_cat(r)), axis=1)

    matched_g = gl[gl["gl_id"].isin(used_g)]
    keys = set(zip(matched_g["reference"], matched_g["amount_eur"]))

    def gl_cat(r):
        if r["reference"] and (r["reference"], r["amount_eur"]) in keys:
            return "Duplicate posting: reverse"
        return "Deposit in transit" if r["amount_eur"] > 0 else "Outstanding payment"

    open_g["category"] = open_g.apply(gl_cat, axis=1)
    return open_b, open_g


def journals(open_b, open_g, errors):
    rows = []
    for _, r in open_b.iterrows():
        a = abs(r["amount_eur"])
        dr, cr = ("1100 Rabobank EUR", r["offset_account"]) if r["amount_eur"] > 0 else (r["offset_account"], "1100 Rabobank EUR")
        rows.append({"source": r["bank_id"], "reason": r["category"], "debit": dr, "credit": cr, "amount_eur": a,
                     "cash_effect": r["amount_eur"]})
    for _, r in open_g[open_g["category"].str.startswith("Duplicate")].iterrows():
        a = abs(r["amount_eur"])
        dr, cr = ("1100 Rabobank EUR", "1600 Accounts payable") if r["amount_eur"] < 0 else ("1300 Accounts receivable", "1100 Rabobank EUR")
        rows.append({"source": r["gl_id"], "reason": f"Reverse duplicate of {r['reference']}", "debit": dr, "credit": cr,
                     "amount_eur": a, "cash_effect": -r["amount_eur"]})
    for _, r in errors.iterrows():
        d = r["difference"]
        dr, cr = ("1100 Rabobank EUR", "1600 Accounts payable") if d > 0 else ("1600 Accounts payable", "1100 Rabobank EUR")
        rows.append({"source": r["gl_id"], "reason": f"Correct amount on {r['reference']}", "debit": dr, "credit": cr,
                     "amount_eur": abs(d), "cash_effect": d})
    return pd.DataFrame(rows)


def statement(bank, gl, opening, open_b, open_g, jnl):
    bank_close = round(opening["bank_balance_30_nov_2026"] + bank["amount_eur"].sum(), 2)
    gl_close = round(opening["ledger_balance_30_nov_2026"] + gl["amount_eur"].sum(), 2)
    timing = open_g[~open_g["category"].str.startswith("Duplicate")]
    dit = timing.loc[timing["amount_eur"] > 0, "amount_eur"].sum()
    outp = timing.loc[timing["amount_eur"] < 0, "amount_eur"].sum()
    adj_bank = round(bank_close + dit + outp, 2)
    adj_gl = round(gl_close + jnl["cash_effect"].sum(), 2) if len(jnl) else gl_close
    lines = [
        ("Balance per bank statement, 31 Dec 2026", bank_close),
        ("Add: deposits in transit", round(dit, 2)),
        ("Less: outstanding payments", round(outp, 2)),
        ("Adjusted bank balance", adj_bank),
        ("", None),
        ("Balance per cash ledger, 31 Dec 2026", gl_close),
    ]
    for reason, grp in jnl.groupby("reason", sort=False):
        lines.append((f"Adjust: {reason}", round(grp["cash_effect"].sum(), 2)))
    lines += [("Adjusted ledger balance", adj_gl), ("", None), ("Unexplained difference", round(adj_bank - adj_gl, 2))]
    return pd.DataFrame(lines, columns=["Reconciliation statement", "EUR"]), round(adj_bank - adj_gl, 2)


def write_report(out_dir, bank, gl, matches, open_b, open_g, errors, jnl, stmt, stats):
    out_dir.mkdir(exist_ok=True)
    m_rows = []
    for m in matches:
        m_rows.append({"rule": m["rule"], "bank_ids": ", ".join(m["bank_ids"]), "gl_ids": ", ".join(m["gl_ids"]),
                       "bank_amount": bank[bank["bank_id"].isin(m["bank_ids"])]["amount_eur"].sum(),
                       "gl_amount": round(gl[gl["gl_id"].isin(m["gl_ids"])]["amount_eur"].sum(), 2),
                       "difference": m["difference"]})
    matched = pd.DataFrame(m_rows)
    summary = pd.DataFrame(list(stats.items()), columns=["Measure", "Value"])
    path = out_dir / "bank_reconciliation_2026-12.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        stmt.to_excel(xw, sheet_name="Reconciliation", index=False, startrow=2)
        summary.to_excel(xw, sheet_name="Reconciliation", index=False, startrow=2, startcol=3)
        matched.to_excel(xw, sheet_name="Matched", index=False)
        open_b.assign(booking_date=open_b["booking_date"].dt.date).to_excel(xw, sheet_name="Unmatched_Bank", index=False)
        open_g.assign(posting_date=open_g["posting_date"].dt.date).to_excel(xw, sheet_name="Unmatched_Ledger", index=False)
        errors.to_excel(xw, sheet_name="Posting_Errors", index=False)
        jnl.to_excel(xw, sheet_name="Proposed_Journals", index=False)
        for sheet in xw.sheets.values():
            for col in sheet.columns:
                width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
                sheet.column_dimensions[col[0].column_letter].width = min(max(12, width + 2), 60)
                for c in col:
                    if isinstance(c.value, float):
                        c.number_format = '#,##0.00;(#,##0.00);"-"'
                    c.font = Font(name="Arial", size=10, bold=(c.row == 1 and sheet.title != "Reconciliation"))
            sheet.page_setup.orientation = "landscape"
            sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
            sheet.sheet_properties.pageSetUpPr.fitToPage = True
        ws = xw.sheets["Reconciliation"]
        ws["A1"] = "Polder Seeds B.V.: bank reconciliation, account 1100 Rabobank EUR, December 2026"
        ws["A1"].font = Font(name="Arial", bold=True, size=13)
        for col, w in zip("ABCDE", [46, 16, 4, 46, 14]):
            ws.column_dimensions[col].width = w
        for row in ws.iter_rows(min_row=3):
            for c in row:
                if c.row == 3 or (row[0].value and str(row[0].value).startswith(("Adjusted", "Unexplained"))
                                  and c.column <= 2):
                    c.font = Font(name="Arial", size=10, bold=True)
        for r in range(4, 4 + len(summary)):
            label = str(ws.cell(row=r, column=4).value)
            ws.cell(row=r, column=5).number_format = ("0.0%" if "rate" in label
                                                      else '#,##0.00;(#,##0.00);"-"' if "EUR" in label else "0")
        ws.freeze_panes = "A4"
    matched.to_csv(out_dir / "matched.csv", index=False)
    open_b.to_csv(out_dir / "unmatched_bank.csv", index=False)
    open_g.to_csv(out_dir / "unmatched_ledger.csv", index=False)
    jnl.to_csv(out_dir / "proposed_journals.csv", index=False)
    stmt.to_csv(out_dir / "reconciliation_statement.csv", index=False)
    return path


def run(data_dir: Path, out_dir: Path):
    bank, gl, opening = load(data_dir)
    matches, errors = match(bank, gl)
    open_b, open_g = classify(bank, gl, matches)
    jnl = journals(open_b, open_g, errors)
    stmt, diff = statement(bank, gl, opening, open_b, open_g, jnl)
    auto = sum(1 for m in matches if not m["rule"].startswith("4"))
    stats = {
        "Bank lines": len(bank),
        "Ledger lines": len(gl),
        "Bank lines matched automatically": sum(len(m["bank_ids"]) for m in matches if not m["rule"].startswith("4")),
        "Ledger lines matched automatically": sum(len(m["gl_ids"]) for m in matches if not m["rule"].startswith("4")),
        "Auto-match rate (bank lines)": round(sum(len(m["bank_ids"]) for m in matches if not m["rule"].startswith("4")) / len(bank), 3),
        "Matches by rule 1 (reference and amount)": sum(m["rule"].startswith("1") for m in matches),
        "Matches by rule 2 (batch total)": sum(m["rule"].startswith("2") for m in matches),
        "Matches by rule 3 (amount and date window)": sum(m["rule"].startswith("3") for m in matches),
        "Posting errors found": len(errors),
        "Open bank items": len(open_b),
        "Open ledger items": len(open_g),
        "Proposed journals": len(jnl),
        "Unexplained difference (EUR)": diff,
    }
    path = write_report(out_dir, bank, gl, matches, open_b, open_g, errors, jnl, stmt, stats)
    return {"stats": stats, "difference": diff, "report": path, "matches": matches, "open_bank": open_b,
            "open_ledger": open_g, "journals": jnl, "statement": stmt, "errors": errors, "auto_matches": auto}


def main():
    here = Path(__file__).resolve().parent
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data", type=Path, default=here / "data")
    p.add_argument("--out", type=Path, default=here / "output")
    a = p.parse_args()
    res = run(a.data, a.out)
    for k, v in res["stats"].items():
        print(f"{k:<46}{v}")
    print("\n" + res["statement"].to_string(index=False, na_rep=""))
    print(f"\nReport written to {res['report']}")
    if abs(res["difference"]) > 0.005:
        raise SystemExit("Reconciliation does not balance: investigate before sign-off")


if __name__ == "__main__":
    main()
