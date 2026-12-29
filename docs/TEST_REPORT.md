# گزارش تست و Build

**تاریخ بررسی:** 2026-12-29

## نتایج تأییدشده در محیط آماده‌سازی

| بررسی | نتیجه |
|---|---|
| `python -m compileall -q .` | موفق |
| `python -m unittest discover -s tests -v` | **40/40 موفق** |
| Router Auto و تشخیص کدنویسی فارسی | تست Mock موفق |
| Router fallback در خرابی Planner و Executor قبل از اولین Token | تست Mock موفق |
| انتخاب دستی Planner/Executor و fallback مدل مفقود | تست Mock موفق |
| ModelManager: unload قبل از role switch | تست موفق |
| ModelManager: جلوگیری از ارسال مدل بزرگ‌تر از بودجهٔ حافظهٔ تستی | تست موفق |
| ModelManager: عدم اجرای مجدد preflight وقتی همان مدل فعال است | تست موفق |
| انتخاب دستی تگ‌های Ollama برای نقش‌ها، اعتبارسنجی نصب بودن و بارگذاری مجدد انتخاب محلی | تست API موفق |
| SQLite: create/message/rename/delete | تست موفق |
| API bearer token، health مستقل از Ollama، shutdown محافظت‌شده، تأیید توکن برای permission endpoints، Context compaction و تنظیمات زنده | تست TestClient موفق |
| PermissionBroker: انتظار برای approval، رد، timeout fail-closed و تصمیم تکراری/ناشناخته | تست thread-safe موفق |
| Plugin manifest loading، permission denial و tool schema | تست موفق |
| اجرای `desktop_backend.py` با Python، health دارای Bearer، رد درخواست بدون Token و endpoint خروج تمیز، بدون Ollama | smoke test زنده موفق؛ PyInstaller EXE در این تست اجرا نشده است |
| Python AST، TypeScript/TSX syntax، JSON/YAML و فایل‌های PNG/ICO | بررسی ایستا و parse اولیه انجام شده؛ TSX syntax با `transpileModule` بررسی شد، نه type-check کامل |
| Figma reference UI | صفحه و آیکون در Figma ایجاد شدند |

## بررسی‌هایی که انجام نشدند

- نصب وابستگی‌های npm در محیط به Timeout ختم شد؛ `npm run build`، type-check کامل و bundle واقعی Vite در این ماشین تأیید نشده‌اند. فقط نحو TSX با TypeScript transpile بررسی شد.
- `cargo` و `rustc` در محیط آماده‌سازی در دسترس نبودند؛ compile کردن Tauri/Rust انجام نشد.
- PyInstaller sidecar و NSIS Installer روی Windows ساخته نشدند.
- GitHub Actions اجرا نشد؛ ابزار اتصال GitHub در دسترس، عملیات dispatch برای شروع workflow ارائه نمی‌کند و مخزن متصل فعلاً فقط Mirror کوچک مستندات/تنظیمات است، نه سورس کامل ZIP در ریشه.
- Ollama محلی لپ‌تاپ کاربر در دسترس این محیط نیست؛ `/api/tags`، وجود مدل‌ها، inference و تعویض واقعی مدل‌ها روی RTX 4060 بررسی نشد.
- عملکرد واقعی qwen3.5 و qwen3-coder با VRAM/RAM کاربر تأیید نشده است.

## وضعیت خروجی

- `NOVA-Setup.exe`: **ساخته نشده است**.
- Portable EXE مستقل: در این نسخه تولید نشده است.
- ZIP حاضر شامل سورس، پروژهٔ Tauri، sidecar spec، آیکون‌ها، تست‌ها و GitHub Actions است؛ شامل EXE نیست.

## ریسک‌ها و محدودیت‌ها

1. کنترل منابع بر پایهٔ اندازهٔ فایل مدل در Ollama، RAM آزاد و VRAM آزادِ گزارش‌شده است؛ تخمین حافظهٔ واقعی KV cache و رفتار offload نیست.
2. Context budget در API بر اساس تعداد پیام و تقریب تعداد کاراکتر است؛ tokenizer دقیق مدل نیست.
3. API desktop محلی با Bearer Token موقت و Loopback حفاظت شده است، ولی OS sandbox برای پلاگین Python نیست.
4. تأیید عملیات حساس در UI برای قابلیت‌هایی فعال می‌شود که مالک پروژه در `configs/permissions.yaml` با `allowed: true` و `require_confirmation: true` فعال کرده باشد. هر تأیید فقط برای همان درخواست است؛ timeout/deny fail-closed می‌ماند. افزونه‌ها همچنان در process میزبان و بدون OS sandbox اجرا می‌شوند.
5. خروجی NSIS در این نسخه امضای Authenticode ندارد.
6. حافظهٔ فعلی، تاریخچهٔ گفتگو و context محدود است؛ semantic memory و auto-summary پیاده‌سازی نشده‌اند.
