# نقشه راه

## مرحله ۰ — اسکلت پایه (این تحویل)

- [x] Ollama client و نقش Planner/Executor
- [x] مدل انحصاری و آزادسازی هنگام تعویض
- [x] Plugin Manifest، نمونه افزونه، Tool Registry
- [x] قرارداد Adapter و UI
- [x] مجوزها و تأیید CLI
- [x] Logging، تست اولیه و PowerShell scripts

## مرحله ۱ — سخت‌سازی هسته

- [ ] آزمون‌های یکپارچه با Ollama محلی و محدودیت منابع
- [ ] فرمت ورودی/خروجی و version compatibility برای Plugin API
- [ ] فرایند جداگانه و ACL برای اجرای افزونه‌های پرریسک
- [ ] چرخه عمر نصب/به‌روزرسانی/حذف با rollback
- [ ] cancellation، timeout per-tool و محدودیت اندازه خروجی

## مرحله ۲ — Adapterهای آماده

- [ ] انتخاب پروژه‌های upstream متن‌باز و ممیزی license/security
- [ ] UI آماده و Chat Interface
- [ ] فایل و اسناد، PDF، Word و PowerPoint
- [ ] جست‌وجو و تحقیق چندمرحله‌ای
- [ ] تصویر، ویدیو و سه‌بعدی
- [ ] مرورگر و کنترل دسکتاپ با مجوزهای دقیق
- [ ] حافظه کوتاه‌مدت و بلندمدت
- [ ] اتصال ابزارهای توسعه و GitHub

## مرحله ۳ — تولیدی‌سازی

- [ ] observability و metrics
- [ ] مدیریت ظرفیت VRAM و سیاست‌های context/model profile
- [ ] قراردادهای تست سازگاری Adapter
- [ ] بسته‌بندی و نصب‌کننده Windows

موارد مرحله‌های بعدی در این تحویل پیاده‌سازی نشده‌اند.
