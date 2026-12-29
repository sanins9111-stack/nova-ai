# گزارش تغییرات NOVA AI Desktop 0.3.0

## معماری و بسته‌بندی

- افزوده شد: پوستهٔ Windows Desktop مبتنی بر Tauri 2 در `src-tauri/`.
- افزوده شد: راه‌اندازی sidecar پایتون از طریق Tauri Shell Plugin؛ انتخاب پورت Loopback، توکن Bearer تصادفی در هر اجرا، بررسی آماده‌بودن API، مدیریت `CommandChild` و بستن process group در خروج برنامه؛ درخواست shutdown محافظت‌شده برای لغو درخواست‌ها و تلاش برای unload مدل پیش از kill.
- افزوده شد: `desktop_backend.py` و `nova-backend.spec` برای ساخت Backend تک‌فایلی با PyInstaller؛ ماژول `api` به hidden imports اضافه شد تا Uvicorn آن را با import-string در نسخهٔ frozen پیدا کند.
- افزوده شد: انتقال SQLite، لاگ و تنظیمات mutable به App Local Data کاربر؛ فایل‌های پیکربندی و ماژول‌های پلاگین از منابع بسته‌شده خوانده می‌شوند.
- افزوده شد: تنظیمات Tauri برای NSIS و آیکون اختصاصی.
- افزوده شد: `.github/workflows/build-windows.yml` برای build روی `windows-latest`، آپلود Artifact و انتشار در Tag.

## Router و منابع مدل

- تغییر: `Router.stream` همچنان Planner/Executor/Tool Registry واقعی را صدا می‌زند، اما تشخیص کدنویسی مستقل از خطای احتمالی طبقه‌بندی Planner نیز بررسی می‌شود.
- افزوده شد: بررسی exact model tags از Ollama `/api/tags` قبل از انتخاب role.
- افزوده شد: fallback گزارش‌شده و دوطرفه در صورت نصب نبودن نقش یا خطای مدل قبل از اولین Token؛ Planner و Executor هر دو می‌توانند با ثبت دلیل به مدل نصب‌شدهٔ دیگر برگردند.
- افزوده شد: نام مدل، route و reason واقعی در رویدادهای meta/done و لاگ Router.
- تغییر: `ModelManager` پیش از درخواست، تخمینی از مدل‌سایز، RAM آزاد و VRAM قابل‌گزارش می‌گیرد؛ کنترل انحصاری بارگذاری قبلی حفظ شده است.
- افزوده شد: `OllamaClient.get_model_size` از اطلاعات tag استفاده می‌کند.
- دست‌نخورده: مقادیر واقعی موجود `qwen3.5:9b` و `qwen3-coder:30b` در `configs/models.yaml`؛ صحت نصب‌شدن آن‌ها روی لپ‌تاپ کاربر هنوز بررسی نشده است.

## API و رابط

- تغییر: React UI از API پورت ثابت در Desktop استفاده نمی‌کند؛ آدرس و توکن موقت را از Tauri IPC می‌گیرد.
- افزوده شد: Bearer authentication در API بسته‌بندی‌شده و CORS محدود به Vite/Tauri originها. `/api/health` فقط liveness Backend را گزارش می‌کند و به Ollama وابسته نیست؛ discovery مدل در endpoint جدا با timeout کوتاه انجام می‌شود.
- افزوده شد: صفحات مدل‌ها، حافظهٔ گفتگو، پلاگین‌ها، تنظیمات Context و گزارش لاگ‌ها.
- افزوده شد: `PermissionBroker` برای نمایش درخواست مجوز به UI و انتظار حداکثر ۱۲۰ ثانیه؛ تأیید/رد برای هر عملیات جداگانه است و deny/timeout fail-closed می‌ماند.
- افزوده شد: نمایش مدل/Route/دلیل Router واقعی، وضعیت Ollama و برآورد RAM/VRAM.
- افزوده شد: تغییر نام گفتگو از UI؛ مسیرهای create/list/read/rename/delete موجود به API واقعی متصل‌اند.
- اصلاح: newline واقعی SSE برای هر فریم، از جمله meta event.
- افزوده شد: پیام راهنمای فارسی برای خطاهای Context limit رایج Ollama.
- حفظ شد: Markdown/GFM، فرمول، RTL، تم روشن/تیره، توقف، کپی و stream واقعی از Ollama.

## قرارداد پلاگین

- حفظ شد: `schemas/plugin-manifest.schema.json`, `PluginManager`, `ToolRegistry`, `PermissionManager`, `PluginContext` و `ToolDefinition` موجود.
- افزوده شد: `ToolDefinition.output_schema` در کنار `input_schema`؛ Registry زیرمجموعهٔ رایج JSON Schema را برای ورودی/خروجی بررسی می‌کند.
- افزوده شد: مستندات استاندارد افزونه و سیاست خطا/مجوز در `docs/plugin_contract.md`.

## تست و مستندات

- افزوده شد: تست‌های Router برای تشخیص فارسی، override مسیر کدنویسی، fallback مدل مفقود و انتخاب دستی.
- افزوده شد: تست‌های API برای bearer token، compaction تاریخچه، بارگذاری/ذخیرهٔ زندهٔ تنظیمات و Context error.
- افزوده شد: تست محدودیت حافظه مدل و بررسی Schema ورودی/خروجی ابزار.
- افزوده شد: README، راهنمای نصب، معماری دسکتاپ، گزارش تست و فهرست حذف‌ها.

## اصلاحات حذف

هیچ فایل سورس از ZIP حذف نشد؛ جزئیات و دلیل در `docs/REMOVED_FILES.md` آمده است.
