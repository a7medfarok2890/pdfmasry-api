# Real-world test files

Files people actually send to the site, for `scripts/e2e/real-world.mjs` (every tool that takes
a file is tried with each of them: it must do its job or say clearly why not). No people in any
photo.

| File | What it is | Where from |
|---|---|---|
| `phone-large.jpg` | 7.4 MB phone photo, 4032×3024, Samsung Galaxy Note 8, original EXIF | [metadata-extractor-images](https://github.com/drewnoakes/metadata-extractor-images) («free to use however you wish») |
| `iphone.heic` | 6.2 MB iPhone 11 Pro HEIC, 3024×4032 | same corpus (`heic/IMG_2928.HEIC`) |
| `portrait-rotated.jpg` | 5.7 MB portrait photo stored sideways (EXIF Orientation = 6), Canon EOS 5D Mark III | same corpus |
| `arabic-scanned.pdf` | 2-page scanned-looking Arabic letter (grey paper, slight tilt, 200 dpi JPEG pages), no text layer | made by `make_fixtures.py` from `scan-page.cjs` (Noto Naskh Arabic) |
| `protected.pdf` | `arabic-scanned.pdf` with an open password: **Masry-2026** (a test value, not a secret) | `make_fixtures.py` (qpdf) |
| `corrupt.pdf` | the first 55% of `arabic-scanned.pdf` plus junk bytes | `make_fixtures.py` |
| `big-80mb.pdf` | about 88 MB of scanned-looking pages — **not in git**, made at test time | `python3 make_fixtures.py big 80` |

Rebuild the generated ones: `node scan-page.cjs && python3 make_fixtures.py` (needs Noto Naskh Arabic, qpdf, Pillow, PyMuPDF).
