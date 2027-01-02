import io, random, sys
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import numpy as np
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
random.seed(7); np.random.seed(7)
import os; os.makedirs('files', exist_ok=True)
fonts = [f for f in ['/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'] ]
font = ImageFont.truetype(fonts[0], 30)
def page(i, color=True):
    W,H = 1654, 2339  # A4 @200dpi
    base = np.full((H,W,3), (238,232,218), np.uint8) if color else np.full((H,W,3), 235, np.uint8)
    noise = np.random.normal(0, 3, (H,W,1)).astype(np.int16)
    img = np.clip(base.astype(np.int16)+noise, 0, 255).astype(np.uint8)
    im = Image.fromarray(img); d = ImageDraw.Draw(im)
    d.rectangle([120,120,W-120,260], outline=(20,40,120), width=4)
    d.text((160,160), f"Invoice / Page {i+1}  - scanned copy", fill=(20,40,120), font=font)
    y=320
    while y < H-200:
        words = ' '.join(random.choice(['lorem','ipsum','total','amount','123.45','date','2026','account','receipt','stamp']) for _ in range(9))
        d.text((140,y), words, fill=(30,30,30), font=font); y += 52
    # stamp + signature in colour
    d.ellipse([W-520,H-520,W-220,H-220], outline=(170,20,30), width=8)
    d.line([(200,H-300),(500,H-350),(700,H-280)], fill=(10,30,160), width=6)
    im = im.rotate(random.uniform(-0.8,0.8), fillcolor=(200,200,200)).filter(ImageFilter.GaussianBlur(0.6))
    b = io.BytesIO(); im.save(b, 'JPEG', quality=72); return b.getvalue()
def pdf(name, n, color=True):
    c = canvas.Canvas(name, pagesize=A4)
    for i in range(n):
        from reportlab.lib.utils import ImageReader
        c.drawImage(ImageReader(io.BytesIO(page(i,color))), 0, 0, *A4); c.showPage()
    c.save()
pdf('files/scan-30p.pdf', 30)
pdf('files/scan-3p.pdf', 3)
# text PDF, 12 pages
c = canvas.Canvas('files/text-12p.pdf', pagesize=A4)
for p in range(12):
    t = c.beginText(60, 780); t.setFont('Helvetica', 11)
    for l in range(60): t.textLine(f"Line {l+1} of page {p+1}: the quick brown fox jumps over the lazy dog 0123456789.")
    c.drawText(t); c.showPage()
c.save()
# a phone-like photo (4032×3024) and a screenshot PNG for the image tool
from PIL import Image as I, ImageDraw as ID
yy, xx = np.mgrid[0:3024, 0:4032]
photo = np.stack([(xx / 4032 * 180 + 40), (yy / 3024 * 150 + 60), ((xx + yy) / 7056 * 120 + 80)], -1)
photo = np.clip(photo + np.random.normal(0, 14, photo.shape), 0, 255).astype('uint8')
I.fromarray(photo).save('files/photo.jpg', quality=92)
a = (np.random.rand(1080, 1920, 3) * 60 + 150).astype('uint8'); im = I.fromarray(a); d = ID.Draw(im)
for i in range(30): d.rectangle([40 + i * 60, 100, 80 + i * 60, 900], fill=(i * 8, 50, 200 - i * 5))
im.save('files/screenshot.png')
c = canvas.Canvas('files/text-40p.pdf', pagesize=A4)
for p in range(40):
    t = c.beginText(60, 780); t.setFont('Helvetica', 11)
    for l in range(60): t.textLine(f"Line {l+1} of page {p+1}: quarterly report, account {p*60+l:05d}, balance {((p+1)*(l+3))%9973}.{l:02d}")
    c.drawText(t); c.showPage()
c.save()
