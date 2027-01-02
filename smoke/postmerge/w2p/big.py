# Word files with big phone photos: ~4 photos (~16 MB) and ~9 photos (~35 MB).
import sys, io
import numpy as np
from PIL import Image
from docx import Document
from docx.shared import Inches
def photo(seed):
    rng = np.random.default_rng(seed)
    base = np.linspace(60, 200, 4032)[None, :, None] + rng.normal(0, 40, (3024, 4032, 3))
    b = io.BytesIO(); Image.fromarray(np.clip(base, 0, 255).astype('uint8')).save(b, 'JPEG', quality=92); b.seek(0); return b
for name, n in (('15-photos-16mb.docx', 4), ('16-photos-35mb.docx', 9)):
    d = Document(); d.add_paragraph('تقرير مصور للموقع')
    for i in range(n): d.add_picture(photo(i), width=Inches(6)); d.add_paragraph(f'صورة {i + 1}')
    d.save(f'{sys.argv[1]}/{name}')
