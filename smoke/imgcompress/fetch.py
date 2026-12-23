"""Real test photos. Most come from the metadata-extractor image corpus
(github.com/drewnoakes/metadata-extractor-images: real camera and phone files with
their original EXIF; "You are free to use these media files however you wish").
The head-and-shoulders portrait comes from Wikimedia Commons when it answers.
Writes in/ and sources.json.  CORPUS=<dir> uses an existing checkout."""
import io, json, os, subprocess, time
from PIL import Image, ImageDraw, ImageOps

REPO = 'https://github.com/drewnoakes/metadata-extractor-images'
PICKS = {
    'phone.jpg': 'jpg/Samsung SM-N950F (Note 8).jpg',
    'portrait-rotated.jpg': 'jpg/Samsung SM-G950F (Galaxy S8).jpg',   # stored landscape, EXIF Orientation=6
    'iphone.heic': 'heic/IMG_2928.HEIC',                              # iPhone 11 Pro
    'huge.jpg': 'jpg/Nikon D750.jpg',                                 # 6016x4016
    'cutout-src.jpg': 'jpg/Google Pixel 2.jpg',
}
BATCH = ['jpg/Apple iPhone 6 plus.jpg', 'jpg/Apple iPhone 6.jpg', 'jpg/Apple iPhone 5.jpg', 'jpg/Apple iPhone 4S.jpg',
         'jpg/LG G3.jpg', 'jpg/OnePlus8.jpg', 'jpg/Motorola XT1068 (Moto G).jpg', 'jpg/Samsung SM-G935L (Galaxy S7 Edge).jpg',
         'jpg/Samsung SM-N910F (Galaxy Note 4).jpg', 'jpg/Samsung SM-N900A (Galaxy Note 3).jpg', 'jpg/Samsung SM-G900F (Galaxy S5).jpg',
         'jpg/Samsung SM-G850F (Galaxy S5 Alpha).jpg', 'jpg/Samsung GT-I9505 (Galaxy S4).jpg', 'jpg/Samsung GT-I9300 (Galaxy SIII).jpg',
         'jpg/Samsung SM-C115 (Galaxy K Zoom).jpg', 'jpg/Samsung SM-C101 (Galaxy S4 Zoom).jpg', 'jpg/Sony ILCE-7M3 (A7M3).jpg',
         'jpg/Sony ILCE-5000 (A5000).jpg', 'jpg/Nikon D810.jpg', 'jpg/Canon EOS 5D Mark III.jpg', 'jpg/Canon EOS 5D Mark II.jpg',
         'jpg/Canon EOS REBEL SL1.jpg', 'jpg/Canon EOS REBEL T3i.jpg', 'jpg/Nikon D7000.jpg', 'jpg/Samsung GT-I9100 (Galaxy SII).jpg']
os.makedirs('in', exist_ok=True)
sources = []

corpus = os.environ.get('CORPUS')
if not corpus:
    corpus = 'corpus'
    if not os.path.isdir(corpus):
        subprocess.run(['git', 'clone', '-q', '--depth', '1', '--filter=blob:none', '--sparse', REPO, corpus], check=True)
    subprocess.run(['git', '-C', corpus, 'sparse-checkout', 'set', '--no-cone', *[f'/{p}' for p in [*PICKS.values(), *BATCH]]], check=True)

def exif(path):
    try:
        e = Image.open(path).getexif()
        return {'make': e.get(271), 'model': e.get(272), 'orientation': e.get(274)}
    except Exception:
        return {}

def path_in(rel):
    for cand in (os.path.join(corpus, rel), os.path.join(corpus, os.path.basename(rel))):
        if os.path.exists(cand):
            return cand
    return None

for name, rel in PICKS.items():
    src = path_in(rel)
    assert src, f'missing {rel}'
    data = open(src, 'rb').read()
    open(f'in/{name}', 'wb').write(data)
    sources.append({'file': name, 'source': f'{REPO}/blob/main/{rel}', 'bytes': len(data), **exif(src)})
    print('got', name, rel, len(data))

# 20 more real camera/phone photos for the batch
n = 0
for rel in BATCH:
    if n == 20:
        break
    src = path_in(rel)
    if not src or os.path.getsize(src) < 800_000:
        continue
    try:
        Image.open(src).verify()
    except Exception:
        continue
    subprocess.run(['cp', src, f'in/batch{n:02d}.jpg'], check=True)
    sources.append({'file': f'batch{n:02d}.jpg', 'source': f'{REPO}/blob/main/{rel}', 'bytes': os.path.getsize(src), **exif(src)})
    n += 1
print('batch photos', n)
assert n == 20, f'only {n} batch photos'

# a PNG with real transparency: the Pixel 2 photo as a round 1600px cut-out (the kind of PNG people convert)
im = ImageOps.exif_transpose(Image.open('in/cutout-src.jpg')).convert('RGB')
im.thumbnail((1600, 1600))
mask = Image.new('L', im.size, 0)
ImageDraw.Draw(mask).ellipse((40, 40, im.width - 40, im.height - 40), fill=255)
im.putalpha(mask)
im.save('in/transparent.png', optimize=True)
os.remove('in/cutout-src.jpg')
sources.append({'file': 'transparent.png', 'note': 'Google Pixel 2.jpg resized to 1600px, oval cut-out with a transparent background'})
print('made transparent.png', os.path.getsize('in/transparent.png'))

# a head-and-shoulders portrait from Wikimedia Commons (best effort: Commons often rate-limits CI)
def commons_portrait():
    import re, requests
    ua = {'User-Agent': 'image-compress-ci-test/1.0 (automated test fixtures)'}
    ok = ('CC0', 'Public domain', 'CC BY 4.0', 'CC BY-SA 4.0', 'CC BY 3.0', 'CC BY-SA 3.0', 'CC BY 2.0', 'CC BY-SA 2.0')
    # haswbstatement:P180=Q5 = "depicts: human" in Commons structured data
    for q in ('filemime:image/jpeg filesize:300,8000 haswbstatement:P180=Q5 headshot',
              'filemime:image/jpeg filesize:300,8000 haswbstatement:P180=Q5 portrait photograph',
              'filemime:image/jpeg filesize:300,8000 haswbstatement:P180=Q5 portrait'):
        for attempt in range(4):
            try:
                j = requests.get('https://commons.wikimedia.org/w/api.php', headers=ua, timeout=60, params=dict(
                    action='query', format='json', generator='search', gsrnamespace=6, gsrsearch=q, gsrlimit=10,
                    prop='imageinfo', iiprop='url|size|extmetadata', iiurlwidth=1600)).json()
            except Exception as e:
                print('commons search error', type(e).__name__); time.sleep(10); continue
            if 'error' in j:
                print('commons search', j['error'].get('code')); time.sleep(15 * (attempt + 1)); continue
            for p in sorted(j.get('query', {}).get('pages', {}).values(), key=lambda p: p.get('index', 0)):
                ii = (p.get('imageinfo') or [{}])[0]
                em = ii.get('extmetadata', {})
                lic = (em.get('LicenseShortName', {}).get('value') or '').strip()
                if not any(lic.startswith(x) for x in ok) or ii.get('height', 0) < ii.get('width', 1):
                    continue
                for url in (ii.get('url'), ii.get('thumburl')):
                    for t in range(3):
                        r = requests.get(url, headers=ua, timeout=120)
                        if r.status_code == 200:
                            open('in/portrait.jpg', 'wb').write(r.content)
                            return {'file': 'portrait.jpg', 'title': p['title'], 'licence': lic, 'url': ii.get('descriptionurl'),
                                    'author': re.sub('<[^>]+>', '', em.get('Artist', {}).get('value', '')).strip(), 'bytes': len(r.content)}
                        print('commons download', r.status_code); time.sleep(12)
            break
    return None

try:
    got = commons_portrait()
except Exception as e:
    got = None; print('portrait failed', type(e).__name__)
if got:
    sources.append(got); print('got portrait.jpg', got['title'], got['bytes'])
else:
    print('no portrait.jpg (Commons unavailable): portrait cases will be skipped')

# a ~30 KB photo
src = Image.open('in/portrait.jpg' if got else 'in/batch00.jpg')
src = ImageOps.exif_transpose(src).convert('RGB')
src.thumbnail((480, 480))
for q in range(90, 30, -5):
    b = io.BytesIO(); src.save(b, 'JPEG', quality=q)
    if b.tell() <= 32_000:
        open('in/small30k.jpg', 'wb').write(b.getvalue()); break
sources.append({'file': 'small30k.jpg', 'note': f"{'portrait.jpg' if got else 'batch00.jpg'} reduced to 480px, about 30 KB"})

json.dump(sources, open('sources.json', 'w'), ensure_ascii=False, indent=1)
print(json.dumps(sources, ensure_ascii=False)[:1500])
