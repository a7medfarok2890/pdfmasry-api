# Scanned-size PDFs with unique pages (A4 photos, JPEG q90, ~5.6 MB a page).
import io, os, numpy as np, fitz
from PIL import Image
os.makedirs('files', exist_ok=True)
base = np.linspace(80, 220, 2480)[None, :, None]
noise = np.random.default_rng(0).normal(0, 38, (3508, 2480, 3)).astype('float32')
def jpeg(seed):
    arr = np.clip(base + np.roll(noise, seed * 37, axis=0) + seed % 7, 0, 255).astype('uint8')
    b = io.BytesIO(); Image.fromarray(arr).save(b, 'JPEG', quality=90); return b.getvalue()
for name, target in (('scan-60mb.pdf', 60), ('scan-120mb.pdf', 120), ('scan-180mb.pdf', 180)):
    d = fitz.open(); i = 0; size = 0
    while size < target * 2**20:
        j = jpeg(i); pg = d.new_page(width=595, height=842); pg.insert_image(pg.rect, stream=j); size += len(j); i += 1
    d.save('files/' + name); d.close(); print('INFO | fixture', name, i, 'pages', round(os.path.getsize('files/' + name) / 2**20, 1), 'MB')
