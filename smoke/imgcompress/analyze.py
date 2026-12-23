"""Checks what the tool produced and writes report.md."""
import json, os, zipfile, io
from PIL import Image, ImageOps
try:
    from pillow_heif import register_heif_opener; register_heif_opener()
except Exception:
    pass
rep = json.load(open('out/report.json'))
cases = {c['id']: c for c in json.load(open('cases.json'))}
def kb(n): return f"{n/1_000_000:.2f} MB" if n >= 1_000_000 else f"{max(1, round(n/1000))} KB"
def orig_info(f):
    im = Image.open(f'in/{f}'); w, h = ImageOps.exif_transpose(im).size if hasattr(im, 'getexif') else im.size
    return os.path.getsize(f'in/{f}'), w, h
lines = ['| الحالة | الأصلي | المطلوب | الناتج | الأبعاد | الوقت | فحص |', '|---|---|---|---|---|---|---|']
checks = []
for r in rep:
    c = cases[r['id']]
    if r.get('failed'):
        lines.append(f"| {r['id']} | — | — | — | — | — | ❌ {r['failed'][:120]} {r.get('state')} {r['errors'][:2]} |"); checks.append(False); continue
    target = c.get('custom') and int(c['custom']) * 1000 or (int(c['query'].split('=')[1]) * 1000 if c.get('query') else None)
    want = kb(target) if target else (c.get('level') or 'recommended') + (f" + {c['format']}" if c.get('format') else '') + (f" + {c['width']}px" if c.get('width') else '')
    if c['files'] == '*batch':
        files = sorted(f for f in os.listdir('in') if f.startswith('batch'))
        before = sum(os.path.getsize(f'in/{f}') for f in files)
        z = zipfile.ZipFile(r['saved'][0]); infos = z.infolist()
        after = sum(i.file_size for i in infos); biggest = max(i.file_size for i in infos)
        ok = z.testzip() is None and len(infos) == len(files) and biggest <= target
        lines.append(f"| {r['id']} ({len(files)} صورة) | {kb(before)} | {want} للصورة | {kb(after)} (أكبر صورة {kb(biggest)}) | — | {r['seconds']:.1f} ث | {'✅' if ok else '❌'} ZIP سليم فيه {len(infos)} |")
        checks.append(ok); continue
    f = c['files'][0]
    ob, ow, oh = orig_info(f)
    out = r['saved'][0] if r['saved'] else None
    if not out:
        lines.append(f"| {r['id']} | {kb(ob)} | {want} | — | — | {r['seconds']:.1f} ث | ❌ ماتحملش |"); checks.append(False); continue
    im = Image.open(out); nb = os.path.getsize(out); nw, nh = im.size
    ex = im.getexif()
    notes = []
    ok = True
    item = r['items'][0]
    if target and r['id'] != 'small-200k' and r['id'] != 'huge-10k':
        ok &= nb <= target; notes.append('≤ المطلوب' if nb <= target else 'أكبر من المطلوب!')
    if r['id'] == 'small-200k':
        same = open(out, 'rb').read() == open(f'in/{f}', 'rb').read()
        ok &= same and 'أصغر من' in item; notes.append('اتسابت زي ما هي' if same else 'اتغيّرت!')
    if r['id'] == 'huge-10k':
        ok &= 'مقدرناش' in item; notes.append('قال مستحيل' if 'مقدرناش' in item else 'ماقالش مستحيل!')
    if r['id'] == 'png-to-jpg':
        px = im.convert('RGB').getpixel((1, 1)); white = min(px) >= 250
        ok &= white and 'بيضا' in item and im.format == 'JPEG'; notes.append(f'خلفية {px}, تنبيه {"✓" if "بيضا" in item else "✗"}')
    if r['id'] == 'heic':
        ok &= im.format == 'JPEG'; notes.append('JPG')
    if r['id'] == 'rotated':
        ok &= (nw < nh) == (ow < oh); notes.append(f'الاتجاه {"صح" if (nw < nh) == (ow < oh) else "غلط"}')
    if len(ex):
        ok &= False; notes.append(f'EXIF لسه موجود ({len(ex)})')
    else:
        notes.append('EXIF اتمسح')
    lines.append(f"| {r['id']} | {kb(ob)} | {want} | {kb(nb)} ({min(99, round((1-nb/ob)*100))}%-) | {ow}×{oh} → {nw}×{nh} | {r['seconds']:.1f} ث | {'✅' if ok else '❌'} {', '.join(notes)} |")
    checks.append(ok)
errs = [e for r in rep for e in r['errors'] if 'Failed to load resource' not in e]  # blocked analytics/badges
open('report.md', 'w').write('\n'.join(lines) + f"\n\nأخطاء في الصفحة: {len(errs)}\n" + f"\n== {sum(checks)}/{len(checks)} passed\n")
print(open('report.md').read())
