# فهرست حذف فایل‌ها و پاک‌سازی Cherry Studio / Gateway

## فایل‌های حذف‌شده از پروژهٔ فعال

**هیچ فایل یا ماژولی از پروژهٔ فعال در این بازنگری حذف نشد.** بررسی سورس فعال نشان داد Gateway اتصال Cherry Studio قبلاً حذف شده و در Changelog همان پروژه ثبت شده است. در ZIP فعلی، `gateway.py` و `start_gateway.bat` در مسیر اجرای اصلی وجود ندارند.

## موارد تاریخی باقی‌مانده

بررسی ZIP پشتیبان تو‌در‌تو `backup/NOVA_AI_original.zip` نشان داد این دو مسیر در آرشیو قدیمی وجود دارند:

- `NOVA_AI/gateway.py`
- `NOVA_AI/start_gateway.bat`

این دو فایل فقط داخل آرشیو تاریخی پشتیبان دیده شدند، نه در سورس فعال. خود ZIP پشتیبان حذف یا بازنویسی نشد؛ چون ممکن است برای بازیابی نسخهٔ قدیمی یا مقایسهٔ تاریخچه مفید باشد و حذف فایل از داخل آن نیز تغییر غیرقابل‌برگشت در سند پشتیبان ایجاد می‌کرد.

## ماژول‌های محافظت‌شده

هیچ‌یک از این بخش‌ها حذف نشدند: `core/`, `interfaces/`, `adapters/`, `plugins/`, `schemas/`, `configs/`, SQLite، تست‌های قبلی، API موجود و مستندات هسته. `Router`, `Planner`, `Executor`, `ModelManager`, `OllamaClient`, `PluginManager`, `ToolRegistry`, `PermissionManager` و `ConversationStore` حفظ شده‌اند.
