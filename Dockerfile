# استخدام نسخة بايثون خفيفة وسريعة
FROM python:3.11-slim

# إعداد بيئة العمل داخل السيرفر
WORKDIR /app

# تحديث النظام وتثبيت الأدوات المساعدة المجانية (للدمج، التقسيم، واستخراج الصور)
RUN apt-get update && apt-get install -y \
    poppler-utils \
    qpdf \
    ghostscript \
    libreoffice \
    fonts-noto-core \
    fonts-hosny-amiri \
    && rm -rf /var/lib/apt/lists/*

# Arabic fonts for Word/Excel to PDF. Word files name Windows fonts the server
# does not have (Simplified Arabic, Traditional Arabic, Arial...), and without
# this LibreOffice drew all Arabic text in DejaVu Sans. Noto Naskh/Sans Arabic
# and Amiri come from Debian above; Cairo is not packaged, so its Regular and
# Bold (static instances of the Google Fonts release, SIL OFL 1.1) are in
# fonts/. The .conf maps each Windows font to the closest of these.
COPY fonts/Cairo-Regular.ttf fonts/Cairo-Bold.ttf fonts/Cairo-OFL.txt /usr/local/share/fonts/cairo/
COPY fonts/99-pdfmasry-arabic.conf /etc/fonts/conf.d/99-pdfmasry-arabic.conf
RUN fc-cache -f

# نسخ ملف المتطلبات وتثبيت المكتبات
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Country lookups for the private visit counter (analytics.py) use DB-IP's
# free country database inside the image: no address leaves the server.
COPY scripts/fetch_geoip.py /tmp/fetch_geoip.py
RUN python /tmp/fetch_geoip.py /app/geo && rm /tmp/fetch_geoip.py

# نسخ باقي ملفات المشروع إلى السيرفر
COPY . .

# Run as an unprivileged user: a bug in LibreOffice, Ghostscript or a PDF
# library can then only reach this app's own files, not the whole container.
# temp_files/ and cache/ are the only places the app writes. HOME gives
# LibreOffice somewhere to write; each conversion still uses its own profile.
RUN useradd --create-home --uid 10001 app \
    && rm -rf /app/temp_files /app/cache \
    && mkdir -p /app/temp_files /app/cache \
    && chown -R app:app /app/temp_files /app/cache
USER app
ENV HOME=/home/app

# أمر تشغيل سيرفر FastAPI مع توافق تام مع بورتات Railway
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
