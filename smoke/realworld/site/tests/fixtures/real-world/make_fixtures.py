"""Builds the generated fixtures. Run from this folder:
    node scan-page.cjs && python3 make_fixtures.py          # arabic-scanned.pdf, protected.pdf, corrupt.pdf
    python3 make_fixtures.py big 80                          # big-80mb.pdf (not committed: too big for git)
"""
import io, os, random, subprocess, sys
from PIL import Image, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)


def scanned():
    """Two pages that look scanned: grey paper, slight tilt, soft, JPEG at about 200 dpi."""
    random.seed(7)
    pages = []
    for i in (1, 2):
        im = Image.open(f'.page{i}.png').convert('L').resize((1654, 2339), Image.LANCZOS)
        im = im.rotate(random.choice((-0.8, 0.6)), resample=Image.BICUBIC, fillcolor=245, expand=False)
        noise = Image.effect_noise(im.size, 18).point(lambda v: 235 + (v - 128) // 10)
        im = Image.composite(im, noise, im.point(lambda v: 255 if v < 200 else 0))
        im = im.filter(ImageFilter.GaussianBlur(0.6)).convert('RGB')
        pages.append(im)
    pages[0].save('arabic-scanned.pdf', save_all=True, append_images=pages[1:], resolution=200, quality=82)
    for i in (1, 2):
        os.remove(f'.page{i}.png')


def protected():
    """The scanned PDF with an open password (Masry-2026): a test value, not a secret."""
    subprocess.run(['qpdf', '--encrypt', 'Masry-2026', 'Masry-2026', '256', '--', 'arabic-scanned.pdf', 'protected.pdf'], check=True)


def corrupt():
    """The first 55% of the scanned PDF, then junk: no cross-reference table, broken stream."""
    data = open('arabic-scanned.pdf', 'rb').read()
    open('corrupt.pdf', 'wb').write(data[: int(len(data) * 0.55)] + b'\x00\xff' * 512)


def big(mb: float):
    """A scanned-looking PDF of about `mb` MB (noisy JPEG pages), made at test time."""
    import fitz
    doc = fitz.open(); size = 0
    while size < mb * 1024 * 1024:
        # A new noisy page each time: PyMuPDF stores an identical image only once.
        im = Image.effect_noise((2480, 3508), 40).convert('RGB')
        b = io.BytesIO(); im.save(b, 'JPEG', quality=90); jpg = b.getvalue()
        p = doc.new_page(width=595, height=842)
        p.insert_image(p.rect, stream=jpg)
        size += len(jpg)
    doc.save(f'big-{int(mb)}mb.pdf', deflate=False, garbage=0)


if __name__ == '__main__':
    if len(sys.argv) > 2 and sys.argv[1] == 'big':
        big(float(sys.argv[2]))
    else:
        scanned(); protected(); corrupt()
    for f in sorted(os.listdir('.')):
        if not f.startswith('.'):
            print(f'{os.path.getsize(f):>10}  {f}')
