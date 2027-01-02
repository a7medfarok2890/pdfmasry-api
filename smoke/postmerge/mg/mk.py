# Fixtures for the merge check: two PDFs, a photo, a wide PNG, an Arabic Word file, an Excel sheet,
# a password PDF, a restricted PDF and a PowerPoint-like file.
import os, zipfile, subprocess
import numpy as np
from PIL import Image
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
os.makedirs('files', exist_ok=True)
for n in (1, 2):
    c = canvas.Canvas(f'files/doc{n}.pdf', pagesize=A4)
    for p in range(2): c.drawString(72, 760, f'PDF {n} page {p+1}'); c.showPage()
    c.save()
Image.fromarray((np.random.rand(3024, 2268, 3) * 80 + 100).astype('uint8')).save('files/photo.jpg', quality=85)
Image.fromarray((np.random.rand(1080, 1920, 3) * 60 + 150).astype('uint8')).save('files/screenshot.png')
from docx import Document
d = Document(); d.add_heading('تقرير شهري', 1); d.add_paragraph('هذا ملف وورد عربي للتجربة. Total: 1,250.00'); d.save('files/report.docx')
import openpyxl
wb = openpyxl.Workbook(); ws = wb.active; ws.append(['البند', 'المبلغ']); ws.append(['إيجار', 5000]); wb.save('files/sheet.xlsx')
with zipfile.ZipFile('files/slides.pptx', 'w') as z:
    z.writestr('[Content_Types].xml', '<Types/>'); z.writestr('ppt/presentation.xml', '<p/>')
subprocess.run(['qpdf', '--encrypt', 'pw123', 'pw123', '256', '--', 'files/doc1.pdf', 'files/protected.pdf'], check=True)
subprocess.run(['qpdf', '--encrypt', '', 'owner', '256', '--print=none', '--', 'files/doc1.pdf', 'files/owner-only.pdf'], check=True)
