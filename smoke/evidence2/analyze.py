import json, subprocess, re, zipfile, difflib
out=[]
def log(s): out.append(s); print(s)
R={r.get('outName',r['tool']):r for r in json.load(open('out/results.json'))}
for k,r in R.items(): log(f"RUN {k}: {r.get('seconds')}s {('ERROR '+r['error']) if r.get('error') else ''}")
# 1. statement xlsx vs truth
try:
    import openpyxl
    truth=json.load(open('files/statement-truth.json'))
    wb=openpyxl.load_workbook('out/statement.xlsx'); 
    cells=[]
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            if any(v not in (None,'') for v in row): cells.append(row)
    log(f"EXCEL sheets={len(wb.worksheets)} nonempty_rows={len(cells)} (truth rows={len(truth['rows'])}+header)")
    def norm(v):
        if v is None: return ''
        if isinstance(v,(int,float)): return f"{float(v):.2f}"
        s=str(v).strip().replace(',','')
        try: return f"{float(s):.2f}"
        except: return s
    # match truth rows by date column anywhere
    flat=[[norm(c) for c in row] for row in cells]
    hits=0; total=0; numeric_ok=0; numeric_total=0; missing=0
    for tr in truth['rows']:
        want=[norm(x) for x in tr]
        cand=[f for f in flat if want[0] in f]
        if not cand: missing+=1; total+=5; continue
        got=max(cand,key=lambda f: sum(1 for w in want if w in f))
        for w in want:
            total+=1
            if w in got: hits+=1
    typed=[c for ws in wb.worksheets for row in ws.iter_rows() for c in row if isinstance(c.value,(int,float))]
    log(f"EXCEL cells matched {hits}/{total} ({100*hits/total:.1f}%), truth rows not found: {missing}, numeric cells: {len(typed)}")
except Exception as e: log(f"EXCEL analyze error {e}")
# 1b. raw dump of both statements for manual comparison
for n in ['statement.xlsx','statement-borders.xlsx']:
    try:
        wb=openpyxl.load_workbook('out/'+n)
        for ws in wb.worksheets:
            log(f"XLSX {n} sheet={ws.title} rows={ws.max_row} cols={ws.max_column}")
            for i,row in enumerate(ws.iter_rows(values_only=True)):
                if i<4: log(f"   {row}")
    except Exception as e: log(f"XLSX {n} error {e}")
# 2. pdf-to-word docx
try:
    z=zipfile.ZipFile('out/report-from-pdf.docx'); x=z.read('word/document.xml').decode()
    tables=len(re.findall(r'<w:tbl>',x)); bold=len(re.findall(r'<w:b/>|<w:b w:val="(?:1|true)"/>',x)); numpr=len(re.findall(r'<w:numPr>',x))
    text=re.sub(r'<[^>]+>','',x.replace('</w:p>','\n'))
    log(f"WORD tables={tables} bold_runs={bold} list_items(numPr)={numpr}")
    for t in ['تقرير المبيعات الشهري','125,400','98,250','45,900','إعداد: قسم المحاسبة','فرع القاهرة حقق أعلى مبيعات']:
        log(f"WORD contains {t!r}: {t in text}")
    log("WORD text: "+ ' | '.join(l.strip() for l in text.split('\n') if l.strip())[:600])
except Exception as e: log(f"WORD analyze error {e}")
# 3. word-to-pdf
for n in ['report-arial','report-simplified','report-traditional']:
    try:
        fonts=subprocess.run(['pdffonts',f'out/{n}.pdf'],capture_output=True,text=True).stdout.strip().splitlines()[2:]
        txt=subprocess.run(['pdftotext','-layout',f'out/{n}.pdf','-'],capture_output=True,text=True).stdout
        pages=subprocess.run(['pdfinfo',f'out/{n}.pdf'],capture_output=True,text=True).stdout
        log(f"W2P {n}: fonts={[ (f.split()[0], 'emb' if ' yes ' in f else 'no') for f in fonts]} pages={re.search(r'Pages:\s+(\d+)',pages).group(1)} has_title={'المبيعات' in txt}")
        subprocess.run(['pdftoppm','-r','80','-png','-singlefile',f'out/{n}.pdf',f'out/{n}-p1'])
    except Exception as e: log(f"W2P {n} error {e}")
# 4. excel-to-pdf
for n in ['wide','wide-fit','statement']:
    try:
        info=subprocess.run(['pdfinfo',f'out/{n}.pdf'],capture_output=True,text=True).stdout
        pg=re.search(r'Pages:\s+(\d+)',info).group(1); size=re.search(r'Page size:\s+(.*)',info).group(1)
        txt=subprocess.run(['pdftotext','-layout','-f','1','-l','1',f'out/{n}.pdf','-'],capture_output=True,text=True).stdout
        log(f"X2P {n}: pages={pg} size={size} p1_has_total={'الإجمالي' in txt} p1_has_month12={'شهر 12' in txt}")
        subprocess.run(['pdftoppm','-r','70','-png','-f','1','-l','2',f'out/{n}.pdf',f'out/{n}-p'])
    except Exception as e: log(f"X2P {n} error {e}")
# 5. protect / unlock
def enc(p): return subprocess.run(['qpdf','--show-encryption',p],capture_output=True,text=True).stdout.replace('\n',' ; ')[:200]
for n in ['protected.pdf','unlocked.pdf','restricted-unlocked.pdf']:
    try: log(f"ENC {n}: {enc('out/'+n)} | pdftotext_without_password_ok={subprocess.run(['pdftotext','out/'+n,'/dev/null'],capture_output=True).returncode==0}")
    except Exception as e: log(f"ENC {n} error {e}")
# 6. OCR accuracy
try:
    truth=open('files/ocr-truth.txt').read().split(); got=open('out/ocr.txt').read().split()
    sm=difflib.SequenceMatcher(a=truth,b=got); m=sum(bl.size for bl in sm.get_matching_blocks())
    cs=difflib.SequenceMatcher(a=''.join(truth),b=''.join(got)).ratio()
    log(f"OCR words={len(truth)} matched_in_order={m} ({100*m/len(truth):.1f}%) char_similarity={100*cs:.1f}% conf={R.get('ocr',{}).get('confidence')} seconds={R.get('ocr',{}).get('seconds')}")
    log("OCR text: "+open('out/ocr.txt').read().replace('\n',' / ')[:500])
except Exception as e: log(f"OCR analyze error {e}")
open('report.txt','w').write('\n'.join(out)+'\n')
