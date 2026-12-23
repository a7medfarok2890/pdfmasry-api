"""Puts DB-IP's free country database (CC BY 4.0, https://db-ip.com) into
geo/ at image build time, so countries are looked up locally: no address is
ever sent to an outside service. Pinned version + checksum; if the download
fails the image still builds and the counter records no country."""
import hashlib
import io
import os
import sys
import tarfile
import urllib.request

VERSION = "2.3.2026060120"
URL = f"https://registry.npmjs.org/@ip-location-db/dbip-country-mmdb/-/dbip-country-mmdb-{VERSION}.tgz"
SHA256 = "5340f28d08f4e666473e0c5dc1c40d9db457ad00603d1f725fb4d8621c624239"
OUT = sys.argv[1] if len(sys.argv) > 1 else "geo"

try:
    data = urllib.request.urlopen(URL, timeout=120).read()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("checksum mismatch")
    os.makedirs(OUT, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for name, target in (("package/dbip-country.mmdb", "dbip-country.mmdb"), ("package/DBIP-LICENSE", "DBIP-LICENSE")):
            with tar.extractfile(name) as src, open(os.path.join(OUT, target), "wb") as dst:
                dst.write(src.read())
    print(f"geoip: DB-IP country {VERSION} installed")
except Exception as exc:
    print(f"geoip: WARNING country database not installed ({type(exc).__name__}: {exc})")
