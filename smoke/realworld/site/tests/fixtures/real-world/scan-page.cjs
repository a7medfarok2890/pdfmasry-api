// Renders two A4 pages of an Arabic form as images (Noto Naskh Arabic), for make_fixtures.py.
const { chromium } = require('playwright');
const path = require('path');
const PAGES = [
  ['طلب استخراج شهادة', 'السيد مدير إدارة الخدمات المحترم', 'تحية طيبة وبعد،', 'أرجو التكرم بالموافقة على استخراج شهادة تفيد بأنني من العاملين بالإدارة منذ عام ألفين وخمسة عشر وحتى تاريخه، وذلك لتقديمها إلى الجهة المختصة.', 'رقم الطلب: ٢٣٥٠٠', 'التاريخ: الخامس من مارس', 'وتفضلوا بقبول فائق الاحترام والتقدير،', 'مقدم الطلب'],
  ['بيانات مكملة', 'العنوان: شارع النصر، الدور الثالث', 'جهة العمل: إدارة الخدمات العامة', 'المرفقات: صورة البطاقة الشخصية، صورة شهادة الميلاد', 'ملاحظة: لا يتم قبول أي طلب بدون توقيع مقدم الطلب وختم الإدارة.', 'يتم التسليم من الأحد إلى الخميس من التاسعة صباحاً حتى الثانية ظهراً.'],
];
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 827, height: 1169 }, deviceScaleFactor: 2 });
  for (const [i, lines] of PAGES.entries()) {
    await p.setContent(`<!doctype html><html dir="rtl"><body style="margin:0;background:#fff;font-family:'Noto Naskh Arabic',serif;color:#111">
      <div style="padding:90px 80px;font-size:22px;line-height:2">${lines.map((l, k) => k === 0 ? `<h1 style="text-align:center;font-size:30px;margin:0 0 40px">${l}</h1>` : `<p style="margin:0 0 14px">${l}</p>`).join('')}</div></body></html>`);
    await p.screenshot({ path: path.join(__dirname, `.page${i + 1}.png`) });
  }
  await b.close();
})();
