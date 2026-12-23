"""Builds the bank-statement PDFs used by tests/test_text_table.py, the way
a bank portal or an accountant would: an .xlsx exported to PDF by
LibreOffice. Run from the repo root:  python tests/fixtures/text_tables/make_fixtures.py
Each PDF gets a <name>.json with the cells the conversion should give."""
import json, os, random, subprocess, sys, tempfile
from datetime import date, timedelta

import openpyxl
from openpyxl.styles import Alignment, Font

HERE = os.path.dirname(os.path.abspath(__file__))
AR_DIGITS = str.maketrans("0123456789,.", "٠١٢٣٤٥٦٧٨٩٬٫")
DESCS_AR = ["سداد فاتورة كهرباء", "تحويل وارد من شركة النيل للتجارة والتوزيع عن فاتورة رقم 4471 لشهر سبتمبر",
            "سحب صراف آلي", "رسوم خدمة", "إيداع نقدي بالفرع", "شراء نقاط بيع", "تحويل صادر إلى حساب توفير"]
DESCS_EN = ["ATM withdrawal", "Salary - Nile Trading Co.", "Card purchase", "Service fee",
            "Transfer to savings", "Cash deposit at branch", "Utility bill payment"]


def money(v):
    return f"{v:,.2f}"


def rows_for(n, seed, descs, start_balance):
    rnd = random.Random(seed)
    bal = start_balance
    out = []
    d = date(2026, 9, 1)
    for i in range(n):
        amount = round(rnd.uniform(50, 4000), 2)
        credit = rnd.random() < 0.4
        bal = round(bal + amount if credit else bal - amount, 2)
        out.append((d + timedelta(days=i), descs[i % len(descs)], f"REF{10400 + i}",
                    None if credit else amount, amount if credit else None, bal))
    return out


def export(wb, name):
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, name + ".xlsx")
        wb.save(src)
        subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", tmp, src],
                       check=True, capture_output=True)
        os.replace(os.path.join(tmp, name + ".pdf"), os.path.join(HERE, name + ".pdf"))


def fit_width(ws):
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_setup.paperSize = 9


def rtl_full():
    """Arabic, 6 columns with two-word headers, centred headers, a title and
    account lines above, long descriptions wrapped inside their cell, 60
    rows over two pages WITHOUT the header repeated, a note under it, and a
    running header and "page N of M" footer on every page."""
    wb = openpyxl.Workbook(); ws = wb.active; ws.sheet_view.rightToLeft = True
    ws.append(["كشف حساب جاري"]); ws["A1"].font = Font(bold=True, size=14)
    ws.append(["رقم الحساب: 1002003004 - الفترة من 2026-09-01 إلى 2026-10-30"])
    ws.append([])
    header = ["تاريخ العملية", "البيان", "رقم المرجع", "مدين", "دائن", "الرصيد"]
    ws.append(header)
    for c in ws[4]:
        c.font = Font(bold=True); c.alignment = Alignment(horizontal="center")
    data = rows_for(60, 7, DESCS_AR, 25000)
    for d, desc, ref, dr, cr, bal in data:
        ws.append([d.isoformat(), desc, ref, dr, cr, bal])
        r = ws.max_row
        ws.cell(r, 2).alignment = Alignment(wrap_text=True, vertical="top")
        for c in (1, 3):
            ws.cell(r, c).alignment = Alignment(vertical="top")
        for c in (4, 5, 6):
            ws.cell(r, c).number_format = "#,##0.00;(#,##0.00)"
            ws.cell(r, c).alignment = Alignment(vertical="top")
    ws.append([]); ws.append(["هذا الكشف صادر آليًا ولا يحتاج إلى توقيع."])
    for col, w in zip("ABCDEF", (14, 34, 12, 12, 12, 13)):
        ws.column_dimensions[col].width = w
    ws.oddHeader.center.text = "بنك النيل - فرع المعادي"
    ws.oddFooter.center.text = "صفحة &P من &N"
    fit_width(ws)
    export(wb, "stmt_rtl_full")
    truth = [[d.isoformat(), desc, ref, dr, cr, bal] for d, desc, ref, dr, cr, bal in data]
    return "stmt_rtl_full", header, truth


def ltr_english():
    """English, Withdrawals/Deposits, header repeated on every page."""
    wb = openpyxl.Workbook(); ws = wb.active
    header = ["Date", "Description", "Withdrawals", "Deposits", "Balance"]
    ws.append(header)
    for c in ws[1]:
        c.font = Font(bold=True)
    data = rows_for(70, 11, DESCS_EN, 9000)
    for d, desc, _, dr, cr, bal in data:
        ws.append([d.strftime("%d/%m/%Y"), desc, dr, cr, bal])
        for c in (3, 4, 5):
            ws.cell(ws.max_row, c).number_format = "#,##0.00;-#,##0.00"
    for col, w in zip("ABCDE", (12, 30, 14, 14, 14)):
        ws.column_dimensions[col].width = w
    ws.print_title_rows = "1:1"
    fit_width(ws)
    export(wb, "stmt_ltr_english")
    truth = [[d.strftime("%d/%m/%Y"), desc, dr, cr, bal] for d, desc, _, dr, cr, bal in data]
    return "stmt_ltr_english", header, truth


def hindi_digits():
    """Arabic with Arabic-Indic digits typed as text, the way many
    Egyptian/Gulf systems print them."""
    wb = openpyxl.Workbook(); ws = wb.active; ws.sheet_view.rightToLeft = True
    header = ["التاريخ", "البيان", "مدين", "دائن", "الرصيد"]
    ws.append(header)
    data = rows_for(25, 5, DESCS_AR[:1] + DESCS_AR[2:], 12000)
    truth = []
    for d, desc, _, dr, cr, bal in data:
        cells = [d.strftime("%Y/%m/%d").translate(AR_DIGITS), desc,
                 money(dr).translate(AR_DIGITS) if dr else None,
                 money(cr).translate(AR_DIGITS) if cr else None,
                 money(bal).translate(AR_DIGITS)]
        ws.append(cells)
        for c in (3, 4, 5):
            ws.cell(ws.max_row, c).alignment = Alignment(horizontal="right")
        truth.append([cells[0], desc, dr, cr, bal])
    for col, w in zip("ABCDE", (14, 26, 14, 14, 14)):
        ws.column_dimensions[col].width = w
    fit_width(ws)
    export(wb, "stmt_hindi_digits")
    return "stmt_hindi_digits", header, truth


if __name__ == "__main__":
    for make in (rtl_full, ltr_english, hindi_digits):
        name, header, rows = make()
        with open(os.path.join(HERE, name + ".json"), "w", encoding="utf-8") as fh:
            json.dump({"header": header, "rows": rows}, fh, ensure_ascii=False, indent=0)
        print("built", name, len(rows), "rows")
