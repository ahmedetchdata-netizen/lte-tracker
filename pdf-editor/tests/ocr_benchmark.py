"""Character accuracy of the built-in OCR on rendered pages: python tests/ocr_benchmark.py [seen] [arabic|numbers|mixed|english ...] [-v]

FRESH was written after the recognition settings were fixed: quote that figure, and never tune on it.
SEEN has been used to find and repair mistakes, so its figure flatters. Each text is set in several fonts, clean and as an imitated bad scan (tilt, blur, noise, shadow, JPEG).
"""
import os
import sys
import tempfile
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage, QTransform  # noqa: E402

from qalam import ocr, scan  # noqa: E402
from qalam.document import Document  # noqa: E402
from qalam.textengine import TextStyle  # noqa: E402

SEEN = {
    "arabic": "السادة شركة النور للتوريدات العامة\nتحية طيبة وبعد، نحيط سيادتكم علمًا بأن الشحنة المتفق عليها وصلت إلى المخازن صباح أمس، "
              "وتبين بعد الفحص أن بعض الصناديق بها كسر نتيجة سوء التغليف.\nلذلك نرجو سرعة إرسال مندوب لمعاينة التالف وتحرير محضر بذلك، "
              "مع استبدال الأصناف المعيبة خلال أسبوع من تاريخه.\nوتفضلوا بقبول فائق الاحترام والتقدير",
    "numbers": "فاتورة ضريبية رقم 30718\nتاريخ الإصدار: 09/08/2025\nالكمية 48 قطعة بسعر 1,275 جنيه للقطعة\nالإجمالي قبل الضريبة 61,200 جنيه\n"
               "قيمة الضريبة المضافة 8,568 جنيه\nالمبلغ المستحق 69,768 جنيه لا غير\nرقم الحساب 100045872291",
    "mixed": "تقرير صيانة المحطة لشهر سبتمبر\nتم تركيب وحدة Huawei جديدة وتحديث النظام إلى الإصدار 7.2\nسرعة التحميل بعد التعديل 86 Mbps والقدرة 40 Watt\n"
             "Please review the attached report before Thursday.\nأي استفسار يرسل على support@company.net أو تليفون 0223456789",
    "english": "Dear Mr. Harrison,\nThank you for your letter of 14 June regarding the delayed delivery. We have checked our records and found that the parcel "
               "left our warehouse on 9 June, but was held at the border for inspection.\nA refund of $245.50 will reach your account within 5 working days.",
}
FRESH = {
    "arabic": "إعلان للسكان الكرام\nتعلن إدارة العمارة عن قطع المياه غدًا من الساعة العاشرة صباحًا حتى الرابعة عصرًا بسبب أعمال إصلاح الخط الرئيسي.\n"
              "نأسف لهذا الإزعاج، ونوصي بتخزين كمية تكفي حاجة الأسرة خلال هذه المدة، وإغلاق الصنابير جيدًا قبل مغادرة المنزل.\nللشكاوى يرجى التوجه إلى حارس المبنى أو ترك ورقة في الصندوق الأخضر بجوار المصعد.",
    "numbers": "كشف مرتب شهر أغسطس 2023\nكود الموظف 5291\nالمرتب الأساسي 11,350 جنيه\nبدل انتقال 940 جنيه\nساعات إضافية 17 ساعة بقيمة 1,462 جنيه\n"
               "تأمينات اجتماعية 1,248 جنيه\nالصافي 12,504 جنيه\nتاريخ الصرف 27/08/2023",
    "mixed": "عرض سعر أجهزة كمبيوتر\nجهاز Lenovo بمعالج Core وذاكرة 16 GB وشاشة 24 بوصة\nالضمان سنتان من تاريخ الاستلام ويشمل الصيانة المنزلية\n"
             "Prices are valid until the end of October.\nللطلب راسلنا على sales@example.org أو اتصل على 01555667788",
    "english": "Minutes of the safety meeting\nThe committee agreed to replace all fire extinguishers on the third floor and to repeat the evacuation drill in March. "
               "Mrs. Wallace will prepare a budget of $3,890 and present it to the board before Friday, 21 February.",
}
TEXTS = SEEN if "seen" in sys.argv else FRESH
TEXTS = {k: v for k, v in TEXTS.items() if k in sys.argv} or TEXTS
FONTS = ["Noto Naskh Arabic", "Cairo", "Amiri", "Tajawal"]


def norm(t):
    return " ".join(unicodedata.normalize("NFKC", t).split())


def distance(a, b):
    row = np.arange(len(b) + 1)
    bb = np.array([ord(c) for c in b])
    for i, c in enumerate(a, 1):
        up = np.minimum(row[1:] + 1, row[:-1] + (bb != ord(c)))
        new = np.concatenate([[i], up])
        row = np.minimum.accumulate(new - np.arange(len(new))) + np.arange(len(new))
    return int(row[-1])


def page(text, font, bad, seed):
    d = Document.blank(1)
    d.add_text(0, (60, 70, 535, 700), text, TextStyle(font, 13, line_height=1.8))
    truth = "\n".join(x.text for x in d.lines(0))
    png = d.pdf[0].get_pixmap(dpi=150 if bad else 200, alpha=False).tobytes("png")
    if bad:
        rng = np.random.default_rng(seed)
        img = QImage.fromData(png).transformed(QTransform().rotate(float(rng.uniform(-2, 2))))
        a = scan.to_array(scan.image_bytes(img))
        a = np.where(a[..., 3:] < 255, 255, a[..., :3]).astype(float)
        a = (a + np.roll(a, 1, 0) + np.roll(a, 1, 1)) / 3
        a = a * np.linspace(rng.uniform(.6, .8), 1, a.shape[1])[None, :, None] + rng.normal(0, 7, a.shape)
        png = scan.to_png(np.clip(a, 0, 255), "JPG", 60)
    d.close()
    d = Document.blank(0)
    f = tempfile.mktemp(suffix=".jpg" if bad else ".png")
    Path(f).write_bytes(png)
    d._append_images([f])
    os.unlink(f)
    data, angle, size = scan.for_ocr(scan.to_array(d.pdf[0].get_pixmap(dpi=250, alpha=False).tobytes("png")))
    f = tempfile.mktemp(suffix=".png")
    Path(f).write_bytes(data)
    return truth, f


def main():
    app = QGuiApplication.instance() or QGuiApplication([])
    from qalam.ui import load_fonts
    load_fonts()
    jobs = [(k, f, bad) for k in TEXTS for f in FONTS for bad in (False, True)]
    pages = [page(TEXTS[k], f, bad, i) for i, (k, f, bad) in enumerate(jobs)]
    t = time.time()
    with ThreadPoolExecutor(max(1, (os.cpu_count() or 2) // 2)) as ex:
        got = list(ex.map(lambda p: ocr.recognize(p[1]).text, pages))
    score, lost = {}, []
    for (k, f, bad), (truth, name), g in zip(jobs, pages, got):
        os.unlink(name)
        a, b = norm(truth), norm(g)
        e = distance(a, b)
        s = score.setdefault((k, bad), [0, 0])
        s[0] += e
        s[1] += len(a)
        if e:
            lost.append((k, f, "bad" if bad else "clean", e, [x for x in a.split() if x not in b.split()][:9], [x for x in b.split() if x not in a.split()][:9]))
    for (k, bad), (e, n) in score.items():
        print(f"{k:8} {'imitated scan' if bad else 'clean':14} {100 * (1 - e / n):6.2f}%  ({e} of {n})")
    for bad in (False, True):
        e, n = (sum(s[i] for (_, b), s in score.items() if b == bad) for i in (0, 1))
        print(f"all      {'imitated scan' if bad else 'clean':14} {100 * (1 - e / n):6.2f}%")
    print(f"{(time.time() - t) / len(jobs):.1f} s per page")
    if "-v" in sys.argv:
        for x in lost:
            print(*x)
    del app


if __name__ == "__main__":
    main()
