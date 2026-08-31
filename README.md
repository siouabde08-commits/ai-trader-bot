# -ai-trader-bot
# -ai-trader-bot

## 📡 قارئ قنوات التليغرام (Telegram Channels Reader)

تطبيق مستقل داخل نفس المستودع لقراءة قنوات التليغرام (أرشيف + مباشر)، تخزينها في
SQLite، والبحث والتصدير، مع استخراج اختياري لإشارات التداول.

```bash
pip install -r requirements-telegram-reader.txt
cp .env.example .env        # ضع TELEGRAM_API_ID و TELEGRAM_API_HASH
python -m telegram_reader login
python -m telegram_reader fetch @channel_name --limit 500
python -m telegram_reader watch @channel_name --signals
```

الدليل الكامل: [TELEGRAM_READER.md](TELEGRAM_READER.md)
