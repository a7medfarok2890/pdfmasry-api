"""page.png → photo-like test files."""
import io, os, random
from PIL import Image, ImageFilter
os.chdir(os.path.dirname(os.path.abspath(__file__)))
random.seed(3)
page = Image.open('in/page.png').convert('RGB')            # 3000×3900
# a phone photo of the page, portrait 3024×4032, slightly soft, warm paper
photo = Image.new('RGB', (3024, 4032), (205, 200, 190))
pg = page.resize((2800, 3640), Image.LANCZOS).filter(ImageFilter.GaussianBlur(1.1))
photo.paste(pg, (112, 196))
noise = Image.effect_noise((3024, 4032), 10).convert('RGB')
photo = Image.blend(photo, noise, 0.06)
# stored sideways with EXIF Orientation=6, as phones do
exif = Image.Exif(); exif[0x0112] = 6; exif[0x010F] = 'samsung'; exif[0x0110] = 'SM-A515F'
photo.transpose(Image.Transpose.ROTATE_90).save('in/photo-rotated.jpg', quality=92, exif=exif.tobytes())
from pillow_heif import register_heif_opener; register_heif_opener()
photo.save('in/photo.heic', quality=85)
photo.resize((900, 1200), Image.LANCZOS).save('in/small.png')
# 30 MB+ image
Image.frombytes('RGB', (3200, 3200), os.urandom(3200 * 3200 * 3)).save('in/huge.png')
# a PDF (not an image)
page.resize((600, 780)).save('in/form.pdf')
for f in sorted(os.listdir('in')):
    print(f, os.path.getsize('in/' + f))
