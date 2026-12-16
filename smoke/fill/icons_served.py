"""Every Font Awesome icon used on the served pages must have its glyph in the font the
browser actually downloads (the CSS and font as served, not the repo files)."""
import io, re, sys, base64, urllib.request
from fontTools.ttLib import TTFont

base = sys.argv[1].rstrip('/')
pages = ['/', '/tools/fill-pdf/', '/tools/pdf-to-word/', '/tools/hijri-date-converter/', '/tools/merge/', '/blog/', '/about/', '/contact/', '/privacy/']
get = lambda u: urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'}), timeout=60).read()
used, css_urls, stale = set(), set(), []
for p in pages:
    html = get(base + p).decode('utf8', 'replace')
    used |= set(re.findall(r'\bfa-[a-z0-9]+(?:-[a-z0-9]+)*', html))
    css_urls |= set(re.findall(r'href="(/_astro/[^"]+\.css)"', html))
    if '/fonts/fa/' in html:
        stale.append(p)
# Scripts can add icons too (e.g. the fill tool's buttons are in HTML, search results are built in JS).
for js in sorted(set(re.findall(r'src="(/_astro/[^"]+\.js)"', get(base + '/tools/fill-pdf/').decode()))):
    used |= set(re.findall(r'\bfa-[a-z0-9]+(?:-[a-z0-9]+)*', get(base + js).decode('utf8', 'replace')))
css = ''.join(get(base + u).decode('utf8', 'replace') for u in css_urls)
fonts = {}
for m in re.finditer(r'font-family:"Font Awesome 6 (Free|Brands)";[^}]*?font-weight:(\d+)[^}]*?src:url\(([^)]+)\)', css):
    fam, weight, url = m.group(1), m.group(2), m.group(3).strip('"\'')
    data = base64.b64decode(url.split(',', 1)[1]) if url.startswith('data:') else get(base + url)
    fonts[(fam, weight)] = (TTFont(io.BytesIO(data)).getBestCmap(), url if not url.startswith('data:') else 'inline')
# Minified CSS writes the code point either escaped ("\\f5b7") or as the literal character,
# and groups selectors (".fa-a:before,.fa-b:before{content:...}").
rules = {}
for sel, val in re.findall(r'([^{}]+)\{content:"([^"]+)"\}', css):
    cp = int(val[1:], 16) if val.startswith('\\') else (ord(val) if len(val) == 1 else None)
    if cp is None:
        continue
    for name in re.findall(r'\.(fa-[a-z0-9-]+):+before', sel):
        rules[name] = cp
not_icons = {'fa-solid', 'fa-regular', 'fa-brands', 'fa-spin', 'fa-solid-900', 'fa-regular-400', 'fa-brands-400'}
brands = {n for n in used if re.search(r'fa-brands\s+' + re.escape(n) + r'\b', ' '.join([]))}
missing_rule, missing_glyph = [], []
solid = fonts.get(('Free', '900'), ({}, ''))[0]
regular = fonts.get(('Free', '400'), ({}, ''))[0]
brand = fonts.get(('Brands', '400'), ({}, ''))[0]
for n in sorted(used - not_icons):
    if n not in rules:
        missing_rule.append(n); continue
    cp = rules[n]
    if cp not in solid and cp not in regular and cp not in brand:
        missing_glyph.append(f'{n} U+{cp:x}')
print(f"{'PASS' if not stale else 'FAIL'} | pages reference no un-hashed /fonts/fa/ font {stale}")
print(f"PASS | served fonts: " + ', '.join(f'{k[0]} {k[1]} -> {v[1]}' for k, v in fonts.items()))
print(f"{'PASS' if not missing_rule else 'FAIL'} | icons used on the pages without a CSS rule: {missing_rule}")
print(f"{'PASS' if not missing_glyph else 'FAIL'} | icons whose glyph is missing from the served fonts: {missing_glyph} (checked {len(used - not_icons)} icons)")
for n in ['fa-signature', 'fa-eraser', 'fa-calendar-days', 'fa-share-nodes', 'fa-wand-magic-sparkles', 'fa-trash-can']:
    cp = rules.get(n)
    print(f"{'PASS' if cp and cp in solid else 'FAIL'} | {n}: glyph in the served solid font")
