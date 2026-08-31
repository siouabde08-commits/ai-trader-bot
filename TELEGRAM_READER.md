# 📡 قارئ قنوات التليغرام — Telegram Channels Reader

تطبيق مستقل يقرأ قنوات التليغرام: يحمّل الأرشيف، يستمع للرسائل الجديدة مباشرة،
يخزّن كل شيء في قاعدة بيانات SQLite، ويتيح البحث والتصدير — بالإضافة إلى استخراج
إشارات التداول اختيارياً (ليتكامل مع بوت التداول في هذا المستودع).

---

## ⚠️ ملاحظة مهمة: لماذا Telethon وليس بوت؟

| الطريقة | ماذا تستطيع قراءته |
|---|---|
| **Bot API** (التوكن الموجود في `config.py`) | فقط القنوات التي يكون البوت **مشرفاً** فيها |
| **MTProto / Telethon** (حساب مستخدم) ✅ | أي قناة عامة، وأي قناة أنت مشترك فيها |

لذلك يستخدم هذا التطبيق حساب المستخدم عبر `api_id` / `api_hash` من
<https://my.telegram.org>. البيانات تُقرأ فقط ولا يتم إرسال أي شيء للقناة.

اقرأ فقط القنوات التي يحق لك الوصول إليها، والتزم بـ
[شروط استخدام تليغرام](https://telegram.org/tos) — القراءة بمعدل كبير جداً قد
تؤدي إلى تقييد الحساب (التطبيق يحترم `FloodWait` تلقائياً).

---

## 🚀 التثبيت

```bash
pip install -r requirements-telegram-reader.txt

cp .env.example .env
nano .env          # ضع TELEGRAM_API_ID و TELEGRAM_API_HASH ورقم الهاتف
```

الحصول على المفاتيح:
1. افتح <https://my.telegram.org> وسجّل الدخول برقم هاتفك.
2. اختر **API development tools** وأنشئ تطبيقاً.
3. انسخ `api_id` و `api_hash` إلى ملف `.env`.

---

## 🔑 تسجيل الدخول (مرة واحدة)

```bash
python -m telegram_reader login
```

سيصلك كود تحقق داخل تليغرام، وبعدها يُحفظ ملف الجلسة `telegram_reader.session`
محلياً فلن تحتاج لتسجيل الدخول مجدداً. (الملف مُستثنى في `.gitignore` — لا ترفعه.)

---

## 📚 الأوامر

### عرض القنوات المتاحة لحسابك
```bash
python -m telegram_reader channels
python -m telegram_reader channels --all      # يشمل المجموعات والمحادثات
```

### تحميل أرشيف قناة
```bash
python -m telegram_reader fetch @channel_name                 # آخر 200 رسالة
python -m telegram_reader fetch @channel_name --limit 0       # كل الرسائل
python -m telegram_reader fetch @a @b --limit 1000            # عدة قنوات
python -m telegram_reader fetch @channel --since-last         # الجديد فقط (تحديث سريع)
python -m telegram_reader fetch @channel --media              # مع تحميل الصور والملفات
```
`--since-last` يكمل من آخر رسالة محفوظة، لذا تكرار الأمر آمن ولا يُنشئ نسخاً مكررة.

### قائمة قنوات من ملف

إذا كان عندك قائمة قنوات جاهزة (مثلاً منسوخة من صفحة ويب أو مجموعة)، ضعها في ملف نصي:

```text
# قنوات منتجات
https://t.me/channel_one
t.me/channel_two
@channel_three
-1001234567890
```

ثم:

```bash
python -m telegram_reader fetch --from-file channels.txt --limit 500
python -m telegram_reader watch --from-file channels.txt --keyword سعر
```

المستخرِج يتعرف على روابط `t.me` وأسماء `@` والمعرّفات الرقمية داخل أي نص —
يمكنك لصق الصفحة كما هي، وسيتم تجاهل النصوص الأخرى وروابط الدعوة الخاصة
(`t.me/joinchat/...`) والمكرّرات.

### الاستماع المباشر للرسائل الجديدة
```bash
python -m telegram_reader watch @channel_name
python -m telegram_reader watch @a @b --keyword BTC --keyword ETH
python -m telegram_reader watch @signals --signals --forward-to me
```
- `--keyword` : لا يحفظ إلا الرسائل التي تحتوي الكلمة (يمكن تكراره).
- `--forward-to me` : يعيد توجيه الرسائل المطابقة إلى «الرسائل المحفوظة» عندك.
- الإيقاف بـ `Ctrl+C`.

### البحث والإحصائيات والتصدير
```bash
python -m telegram_reader search "BTC" --limit 20
python -m telegram_reader stats

python -m telegram_reader export -o messages.json -f json
python -m telegram_reader export -o messages.csv  -f csv --channel @channel_name
python -m telegram_reader export -o messages.txt  -f txt --since 2026-01-01
```
الصيغ المدعومة: `json` و `jsonl` و `csv` (يفتح مباشرة في Excel) و `txt`.

### إشارات التداول (اختياري)
```bash
python -m telegram_reader fetch @signals_channel --signals   # أثناء التحميل
python -m telegram_reader signals --rescan                   # إعادة تحليل ما هو محفوظ
python -m telegram_reader signals --limit 20                 # عرض الإشارات
```
المحلّل يتعرف على الصيغ الشائعة بالعربية والإنجليزية:

```
🚀 LONG #BTC/USDT              صفقة شراء BTC/USDT
Entry: 65000 - 65500           الدخول: 65000
Targets: 66000, 67000          الأهداف: 66000 - 67000
SL: 63900                      وقف الخسارة: 64000
Leverage: 10x                  الرافعة: 5x
```

> ⚠️ التحليل تقديري (heuristic) لأن القنوات لا تتبع صيغة موحّدة. تعامل مع النتيجة
> كاقتراح للمراجعة، ولا تربطها بتنفيذ صفقات آلي دون تدقيق.

### خيارات عامة
```bash
python -m telegram_reader --db other.db stats     # قاعدة بيانات أخرى
python -m telegram_reader --env prod.env fetch @x # ملف إعدادات آخر
python -m telegram_reader -v fetch @x             # سجلّ تفصيلي
```
الخيارات العامة (`--db`, `--env`, `-v`) تأتي **قبل** اسم الأمر.

---

## 🗄️ قاعدة البيانات

ملف SQLite واحد (`telegram_messages.db`) فيه ثلاثة جداول:

| الجدول | المحتوى |
|---|---|
| `channels` | المعرّف، اليوزرنيم، الاسم، النوع |
| `messages` | نص الرسالة، التاريخ، المُرسِل، المشاهدات، التوجيهات، نوع الوسائط ومسارها |
| `signals` | الإشارات المستخرجة (الرمز، الاتجاه، الدخول، الأهداف، الوقف، الرافعة) |

المفتاح الأساسي `(channel_id, message_id)` يمنع التكرار، لذلك يمكن إعادة تشغيل أي
أمر بأمان. للاستعلام المباشر:

```bash
sqlite3 telegram_messages.db "SELECT date, text FROM messages ORDER BY date_ts DESC LIMIT 10;"
```

---

## 🧩 الاستخدام كمكتبة داخل بايثون

```python
import asyncio
from telegram_reader import ReaderConfig
from telegram_reader.reader import TelegramReader

async def main():
    config = ReaderConfig.from_env()
    config.parse_signals = True
    async with TelegramReader(config) as reader:
        await reader.fetch_history("@channel_name", limit=500, since_last=True)

        def on_message(row, message):
            print(row["date"], row["text"][:80])

        await reader.watch(["@channel_name"], on_message=on_message)

asyncio.run(main())
```

---

## 🧪 الاختبارات

```bash
python -m unittest discover -s tests -v
```
تغطي تحليل الإشارات (عربي/إنجليزي)، وتطبيع أسماء القنوات، وعمليات قاعدة البيانات.
لا تحتاج اتصالاً بالشبكة ولا حساب تليغرام.

---

## 🔒 الأمان

- `.env`، ملفات `*.session`، وقاعدة البيانات كلها في `.gitignore` — لا ترفعها.
- ملف الجلسة يعادل صلاحية الدخول إلى حسابك، عامله كأنه كلمة مرور.
- إذا تسرّب: ألغِه من تليغرام عبر **Settings → Devices → Terminate session**.
