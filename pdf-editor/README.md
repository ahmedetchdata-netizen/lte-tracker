# قلم · Qalam

برنامج ويندوز لتعديل ملفات PDF، وفيه قراءة نص (OCR) عربي وإنجليزي. بيشتغل كله على جهازك: مفيش سيرفر، ومفيش ملف بيترفع لأي مكان.

## التشغيل

نزّل `Qalam-Setup.exe` وشغّله. بيتثبت لحسابك بس، من غير كلمة سر أدمن. محتاج ويندوز 10 (إصدار 1809 أو أحدث) أو ويندوز 11، نسخة 64-bit.

## إزاي تستخدمه

مفيش أوضاع ولا قوائم متدارية. فيه مؤشر واحد:

| عايز | اعمل |
|---|---|
| تنسخ أو تظلل كلام | حدده بالماوس |
| تعدّل سطر | دوس عليه مرتين واكتب |
| تحرّك صورة أو تكبّرها | دوس عليها واسحبها |
| أي حاجة تانية | `Ctrl+K` واكتب اللي عايزه بالعربي أو بالإنجليزي |

## المميزات

- **النص:** تعديل في مكانه بنفس الحجم واللون، إضافة، حذف، نقل، بحث واستبدال (البحث بيتجاهل الهمزات والتشكيل).
- **الاسكان:** الكلام بيتقرا لوحده وإنت بتتصفح، فتقدر تحدده وتعدّله كأنه نص عادي حتى لو الصفحة مايلة أو فيها ضل. وفيه تعديل ميل وتبييض ورق.
- **الصور:** نقل، تكبير، لف، قص، استبدال، حفظ، وشيل الخلفية.
- **التوقيع:** ارسمه، اكتبه، أو صوّره من على ورقة والخلفية بتتشال لوحدها. وفيه أختام.
- **الصفحات:** ترتيب، حذف، دمج، تقسيم، لف، قص، كذا صفحة في الورقة، ترقيم، علامة مائية.
- **الخصوصية:** بيدوّر على أرقام قومية وتليفونات وكروت وإيميلات ويشيلها من الملف نفسه، مش مجرد يغطيها. وفيه كلمة سر AES-256.
- **التصدير:** Word بنص عربي سليم، نص، صور، ونسخ جدول للـ Excel.
- **النماذج والملاحظات:** ملء وإنشاء خانات، تظليل، رسم، أشكال، روابط، علامات مرجعية، مرفقات.
- **آلة الزمن:** سجل بكل تعديل ترجع لأي خطوة فيه، وزرار «الأصل» تفضل دايس عليه تشوف الملف كان إيه.
- **الاسترجاع:** لو الجهاز قفل فجأة، الشغل اللي متحفظش بيرجع.

## حدود معروفة

- التوقيع صورة، مش توقيع رقمي بشهادة.
- الـ OCR للكلام المطبوع، مش لخط الإيد.
- السطر المتعدل بيستخدم أقرب خط متاح لو الخط الأصلي مش موجود.
- النص المايل أكتر من 15 درجة بيتنسخ ويتمسح، لكن مش بيتعدل في مكانه.

## For developers

```sh
pip install -r requirements.txt pytest
python packaging/build.py --only-models     # recognition models, 28 MB
python main.py                              # needs Tesseract 5 on the PATH
python -m pytest tests
python tests/ocr_benchmark.py               # accuracy on pages rendered from unseen text
```

Windows installer: `pip install pyinstaller pefile`, install NSIS and Tesseract, then
`python packaging/build.py --tesseract "C:/Program Files/Tesseract-OCR"`. The `Qalam` workflow does the same and tests the result.

| File | Holds |
|---|---|
| `qalam/document.py` | every change to a PDF, with undo |
| `qalam/textengine.py`, `pagetext.py` | writing Arabic that can be searched, and reading it back in order |
| `qalam/ocr.py`, `scan.py`, `live.py` | recognition, clean-up of scans, background queue |
| `qalam/canvas.py`, `app.py`, `dialogs.py`, `ui.py` | the interface |

Licence: AGPL-3.0, because of PyMuPDF. Fonts are under the OFL, icons are from Lucide (ISC); see `assets/licenses`.
