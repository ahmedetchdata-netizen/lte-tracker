# قلم · Qalam

برنامج ويندوز لتعديل ملفات PDF، وفيه قراءة نص (OCR) عربي وإنجليزي. بيشتغل كله على جهازك: مفيش سيرفر، ومفيش ملف بيترفع لأي مكان.

## التشغيل

نزّل `Qalam-Setup.exe` وشغّله. بيتثبت لحسابك بس، من غير كلمة سر أدمن. محتاج ويندوز 10 (إصدار 1809 أو أحدث) أو ويندوز 11، نسخة 64-bit.

## إزاي تستخدمه

مفيش أوضاع ولا قوائم متدارية. فيه مؤشر واحد:

| عايز | اعمل |
|---|---|
| تحدد كلمة | دوس عليها، ومن الشريط توسّعها للسطر أو الفقرة أو الخانة |
| تنسخ أو تظلل كذا كلمة | اسحب عليهم (مع `Alt` التحديد بيبقى بالحرف) |
| تعدّل كلمة | دوس عليها مرتين، اكتب، و`Enter`. `Tab` للكلمة اللي بعدها |
| تعدّل خانة في جدول | دوس فيها مرتين. `Tab` للخانة اللي بعدها |
| تضيف أو تحذف صف أو عمود | دوس في خانة، والأزرار في الشريط اللي بيظهر |
| تحرّك صورة أو تكبّرها | دوس عليها واسحبها |
| أي حاجة تانية | `Ctrl+K` واكتب اللي عايزه بالعربي أو بالإنجليزي |

## المميزات

- **النص:** تعديل كلمة كلمة والباقي ثابت مكانه. الكلمة الجديدة بتاخد نفس شكل القديمة: حروف الخط اللي جوه الملف نفسه، والحجم واللون والتقل والميل والشفافية. إضافة، حذف، نقل، بحث واستبدال (البحث بيتجاهل الهمزات والتشكيل).
- **الجداول:** التعديل بيفضل جوه الخانة، إضافة وحذف صفوف وأعمدة، تحديد خانات ونسخها لـ Excel، ورسم جدول جديد. بيشتغل كمان على الجداول اللي في اسكان أو صورة، حتى لو مايلة. ولو الصورة متاخدة بالموبايل وكل جدول فيها مايل لوحده، أو خطوطه باهتة، أو الهيدر رمادي بكلام فاتح، كل جدول بيتعدل ويتقري لوحده، والكلام الجديد بينزل بنفس ميله ودرجته.
- **الاسكان:** الكلمة المتعدلة بتتطبع جوه الصورة بنفس البهتان والنعومة وحبيبات الورق. الكلام بيتقرا لوحده وإنت بتتصفح، فتقدر تحدده وتعدّله كأنه نص عادي حتى لو الصفحة مايلة أو فيها ضل. وفيه تعديل ميل وتبييض ورق.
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
- لو الكلمة الجديدة فيها حرف مش موجود في خط الملف، بيستخدم الخط من جهازك، ولو مش عندك بياخد أقرب خط شبهه.
- كلمة أطول من القديمة بتزق بقية جملتها هي بس.
- الجدول لازم يكون ليه خطوط عشان يتعرف كجدول.
- العمود الجديد بياخد مكانه من الفراغ اللي جنب الجدول ومن الفراغ اللي جوه الأعمدة، من غير ما يصغّر الكلام. لو مفيش مكان خالص، البرنامج بيقول.
- صور الشاشات بتتقرا أقل دقة من الاسكان، فراجع الكلام اللي بيطلع منها.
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
| `qalam/samefont.py`, `fontmatch.py`, `finish.py` | the look of a changed word: letters of the file's own fonts, the font of a scan, its ink and grain |
| `qalam/tables.py`, `cells.py` | finding tables; changing cells, rows and columns |
| `qalam/regrid.py`, `content.py` | where everything goes when a table changes; rewriting the drawing of a page in place |
| `qalam/ocr.py`, `ocrtable.py`, `digits.py`, `scan.py`, `live.py` | recognition, tables and codes in pictures, clean-up of scans, background queue |
| `qalam/canvas.py`, `picking.py`, `app.py`, `dialogs.py`, `ui.py` | the interface; what a click selects |

Licence: AGPL-3.0, because of PyMuPDF. Fonts are under the OFL, icons are from Lucide (ISC); see `assets/licenses`.
