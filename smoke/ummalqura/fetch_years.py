"""Downloads the official Umm al-Qura calendar (KACST) year by year and keeps, for each
Hijri month, the Gregorian date of its first day and its length.

Source: the API behind https://ummulqura.org.sa (King Abdulaziz City for Science and
Technology), endpoint GetPrayerHijriYear, which returns every day of a Hijri year with
its Gregorian date. Run politely: one request at a time with a pause."""
import json, sys, time, urllib.request, datetime

API = 'https://umqserv.kacst.gov.sa/api/v1/Prayer/GetPrayerHijriYear?lang=ar&format=12&yh={y}&lat=21.4267&lon=39.8261&zone=3'
first, last = int(sys.argv[1]), int(sys.argv[2])
out = {'source': 'https://umqserv.kacst.gov.sa/api/v1/Prayer/GetPrayerHijriYear (KACST, used by ummulqura.org.sa)', 'fetched': datetime.datetime.utcnow().isoformat() + 'Z', 'years': {}, 'errors': {}}
for y in range(first, last + 1):
    try:
        req = urllib.request.Request(API.format(y=y), headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json'})
        days = json.load(urllib.request.urlopen(req, timeout=60))
        months = {}
        for d in days:
            h, g = d['hijriDate'], d['gregorianDate']
            if h['year'] != y:
                continue
            key = h['month']
            months.setdefault(key, {'days': 0, 'firstDay': None, 'start': None})
            months[key]['days'] += 1
            if h['day'] == 1:
                months[key]['start'] = f"{g['year']:04d}-{g['month']:02d}-{g['day']:02d}"
            # Also check the days are consecutive Gregorian dates.
        out['years'][y] = [[m, months[m]['start'], months[m]['days']] for m in sorted(months)]
        print(y, 'ok', len(days), 'days', [months[m]['days'] for m in sorted(months)], flush=True)
    except Exception as e:  # noqa: BLE001
        out['errors'][y] = str(e)[:200]
        print(y, 'error', str(e)[:120], flush=True)
    time.sleep(0.4)
json.dump(out, open(f'official-{first}-{last}.json', 'w'), ensure_ascii=False)
