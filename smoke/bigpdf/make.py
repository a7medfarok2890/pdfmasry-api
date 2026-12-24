"""Scanned-looking PDFs of a given size (pages = noisy JPEG scans). make.py <name> <MB>"""
import io, os, sys, random
import fitz
from PIL import Image, ImageDraw
name, target = sys.argv[1], float(sys.argv[2]) * 1024 * 1024
random.seed(1)
def page_jpeg(i):
    im = Image.effect_noise((2480, 3508), 40).convert('RGB')
    d = ImageDraw.Draw(im)
    for y in range(300, 3300, 90):
        d.rectangle((200, y, 200 + random.randint(1200, 2000), y + 30), fill=(40, 40, 40))
    d.text((200, 150), f'page {i + 1}', fill=(0, 0, 0))
    b = io.BytesIO(); im.save(b, 'JPEG', quality=90); return b.getvalue()
doc = fitz.open(); size = 0; i = 0
jpgs = [page_jpeg(k) for k in range(6)]
while size < target:
    data = jpgs[i % 6] + b''  # distinct objects: fitz stores each insert separately
    p = doc.new_page(width=595, height=842)
    p.insert_image(p.rect, stream=data)
    size += len(data); i += 1
doc.save(f'in/{name}', deflate=False, garbage=0)
print(name, i, 'pages', os.path.getsize(f'in/{name}'))
