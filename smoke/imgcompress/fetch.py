"""Real test photos from Wikimedia Commons (free licences only), plus files
made from them. Writes in/ and sources.json (title, author, licence, URL)."""
import io, json, os, subprocess, sys, time
import requests
from PIL import Image

API = 'https://commons.wikimedia.org/w/api.php'
UA = {'User-Agent': 'pdfmasry-ci-image-test/1.0 (automated test fixtures)'}
OK = ('CC0', 'Public domain', 'CC BY 4.0', 'CC BY-SA 4.0', 'CC BY 3.0', 'CC BY-SA 3.0', 'CC BY 2.0', 'CC BY-SA 2.0')
PHONES = ('apple', 'samsung', 'google', 'huawei', 'xiaomi', 'oneplus', 'motorola', 'sony', 'oppo', 'vivo', 'nokia', 'lg')
os.makedirs('in', exist_ok=True)
sources = []

def search(q, n=50, exif=False):
    # Without EXIF metadata, and in pages of 20, so the API does not cut imageinfo off (it continues instead).
    n = n if exif else 20
    for attempt in range(5):
        try:
            r = requests.get(API, params=dict(action='query', format='json', generator='search', gsrnamespace=6, gsrsearch=q,
                             gsrlimit=n, prop='imageinfo', iiprop='url|size|mime|extmetadata' + ('|metadata' if exif else '')),
                             headers=UA, timeout=60)
            j = r.json()
            if j.get('error', {}).get('code') == 'cirrussearch-too-busy-error':
                print('search busy, waiting'); time.sleep(15 + attempt * 15); continue
            pages = j.get('query', {}).get('pages', {})
            out = [p for p in pages.values() if p.get('imageinfo')]
            print(f'search {q!r}: {len(pages)} pages, {len(out)} with info', j.get('error', ''), r.status_code)
            return out
        except Exception as e:
            print('search retry', e); time.sleep(5)
    return []

def meta(ii, key):
    for m in ii.get('metadata') or []:
        if m.get('name') == key:
            return m.get('value')
    return None

def lic(ii):
    em = ii.get('extmetadata', {})
    return (em.get('LicenseShortName', {}).get('value') or '').strip(), em.get('Artist', {}).get('value', '')

def usable(p, phone=False):
    ii = p['imageinfo'][0]
    l, _ = lic(ii)
    if not any(l.startswith(x) for x in OK):
        return False
    if phone:
        make = str(meta(ii, 'Make') or '').lower()
        return any(x in make for x in PHONES)
    return True

def download(url):
    """Fetch an image, retrying on 429/5xx and on anything that is not a decodable image."""
    for attempt in range(4):
        time.sleep(3)
        try:
            r = requests.get(url, headers=UA, timeout=180)
            if r.status_code == 200:
                Image.open(io.BytesIO(r.content)).verify()
                return r.content
            print('download', r.status_code, url, 'retry-after', r.headers.get('retry-after'))
            if r.headers.get('retry-after', '').isdigit():
                time.sleep(min(int(r.headers['retry-after']), 620) if attempt < 2 else 60)
        except Exception as e:
            print('download error', type(e).__name__, url)
    return None

def get(p, name):
    ii = p['imageinfo'][0]
    data = download(ii['url'])
    if data is None:
        print('skip', name, p['title']); return None
    open(f'in/{name}', 'wb').write(data)
    l, artist = lic(ii)
    import re
    sources.append({'file': name, 'title': p['title'], 'licence': l, 'author': re.sub('<[^>]+>', '', artist).strip(),
                    'url': ii.get('descriptionurl'), 'bytes': len(data), 'make': meta(ii, 'Make'), 'model': meta(ii, 'Model'),
                    'orientation': meta(ii, 'Orientation')})
    print('got', name, p['title'], len(data), l)
    return data

# 1. phone photos 3.5–9.5 MB (one near 8 MB is "phone.jpg"; 20 more for the batch)
phones = [p for q in ('filemime:image/jpeg filesize:3500,9500 iPhone', 'filemime:image/jpeg filesize:3500,9500 Samsung Galaxy',
                      'filemime:image/jpeg filesize:2000,9500 smartphone photo', 'filemime:image/jpeg filesize:2000,9500 Pixel phone', 'filemime:image/jpeg filesize:6000,9500 Xiaomi', 'filemime:image/jpeg filesize:6000,9500 iPhone 13')
          for p in search(q, exif=True)]
seen, uniq = set(), []
for p in phones:
    if p['title'] not in seen and usable(p, phone=True):
        seen.add(p['title']); uniq.append(p)
print('phone candidates', len(uniq))
uniq.sort(key=lambda p: abs(p['imageinfo'][0]['size'] - 8_000_000))
for i, p in enumerate(uniq):
    if get(p, 'phone.jpg'):
        uniq = uniq[i + 1:]; break
rot = next((p for p in uniq if str(meta(p['imageinfo'][0], 'Orientation')) in ('6', '8')), None)
if rot and not get(rot, 'portrait-rotated.jpg'):
    rot = None

# 2. a head-and-shoulders portrait
def first(queries, name, **kw):
    for q in queries:
        found = search(q)
        print('  usable:', sum(usable(p, **kw) for p in found), [lic(p['imageinfo'][0])[0] for p in found][:8])
        for p in found:
            if usable(p, **kw) and get(p, name):
                return True
    return False

assert first(['filemime:image/jpeg filesize:400,6000 headshot', 'filemime:image/jpeg filesize:400,6000 portrait photograph',
              'filemime:image/jpeg filesize:300,8000 portrait'], 'portrait.jpg'), 'no portrait'

# 3. a big photo for 6000×4000
assert first(['filemime:image/jpeg filew:>6000 fileh:>4000 landscape', 'filemime:image/jpeg filew:>6000 fileh:>4000',
              'filemime:image/jpeg filesize:8000,25000 landscape'], 'big-src.jpg'), 'no big photo'
im = Image.open('in/big-src.jpg').convert('RGB')
w, h = im.size
s = max(6000 / w, 4000 / h)
im = im.resize((round(w * s), round(h * s)), Image.LANCZOS)
l, t = (im.width - 6000) // 2, (im.height - 4000) // 2
im.crop((l, t, l + 6000, t + 4000)).save('in/huge.jpg', quality=90)

# 4. a transparent PNG
pngs = [p for q in ('filemime:image/png filesize:150,3000 transparent background', 'filemime:image/png filesize:150,3000 cutout',
                    'filemime:image/png filesize:100,3000 isolated') for p in search(q) if usable(p)]
for p in pngs:
    d = download(p['imageinfo'][0]['url'])
    if d is None: continue
    im = Image.open(io.BytesIO(d))
    if im.mode in ('RGBA', 'LA', 'P') and 'A' in im.convert('RGBA').getbands() and min(im.convert('RGBA').getchannel('A').getextrema()) < 10:
        open('in/transparent.png', 'wb').write(d)
        l, artist = lic(p['imageinfo'][0])
        sources.append({'file': 'transparent.png', 'title': p['title'], 'licence': l, 'url': p['imageinfo'][0].get('descriptionurl'), 'bytes': len(d)})
        print('got transparent.png', p['title'], len(d)); break
assert os.path.exists('in/transparent.png'), 'no transparent png'

# 5. a ~30 KB photo, made from the portrait
src = Image.open('in/portrait.jpg').convert('RGB')
src.thumbnail((480, 480))
for q in range(90, 30, -5):
    b = io.BytesIO(); src.save(b, 'JPEG', quality=q)
    if b.tell() <= 32_000:
        open('in/small30k.jpg', 'wb').write(b.getvalue()); break

# 6. HEIC: the phone photo saved the way an iPhone stores it
try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
    ph = Image.open('in/phone.jpg')
    from PIL import ImageOps
    ImageOps.exif_transpose(ph).save('in/iphone.heic', quality=85)
    print('made iphone.heic', os.path.getsize('in/iphone.heic'))
except Exception as e:
    print('heic failed', e)

# 7. the 20-photo batch: crops of the real photos above (Wikimedia rate-limits original downloads),
#    each saved as a camera-like JPEG (quality 92, 2–4 MB)
import random
random.seed(7)
srcs = [Image.open(f'in/{f}').convert('RGB') for f in ('big-src.jpg', 'phone.jpg') if os.path.exists(f'in/{f}')]
for i in range(20):
    im = srcs[i % len(srcs)]
    portrait = i % 3 == 0
    cw, ch = (3000, 4000) if portrait else (4000, 3000)
    k = min(1, im.width / cw, im.height / ch) * random.uniform(0.75, 1)
    cw, ch = int(cw * k), int(ch * k)
    x, y = random.randint(0, im.width - cw), random.randint(0, im.height - ch)
    im.crop((x, y, x + cw, y + ch)).save(f'in/batch{i:02d}.jpg', quality=92)
sources.append({'file': 'batch00..19.jpg', 'note': 'crops of big-src.jpg and phone.jpg saved at JPEG quality 92'})

# 8. a portrait photo stored sideways with an EXIF Orientation tag (as phones do), if none was found
if not rot:
    subprocess.run(['cp', 'in/batch01.jpg', 'in/portrait-rotated.jpg'], check=True)
    subprocess.run(['exiftool', '-overwrite_original', '-n', '-Orientation=6', 'in/portrait-rotated.jpg'], check=True)
    sources.append({'file': 'portrait-rotated.jpg', 'note': 'batch01.jpg (landscape crop) with EXIF Orientation=6 set losslessly (exiftool)'})

json.dump(sources, open('sources.json', 'w'), ensure_ascii=False, indent=1)
