# راهنمای توسعه Adapter

Adapter باید یک پروژه آماده و مستقل را پشت قرارداد پایدار NOVA قرار دهد؛ منطق تخصصی را دوباره داخل Core پیاده‌سازی نکنید.

## قرارداد پایه

`interfaces/adapter_interface.py` یک Protocol با متدهای زیر تعریف می‌کند:

- `initialize(config)` برای بارگذاری تنظیمات مستقل Adapter
- `healthcheck()` برای تشخیص آمادگی سرویس/پروژه خارجی
- `invoke(operation, payload)` برای تبدیل ورودی استاندارد NOVA به فراخوانی ابزار خارجی و بازگرداندن خروجی استاندارد
- `close()` برای آزادسازی منابع

## چک‌لیست اتصال

1. پروژه upstream را در پوشه Adapter یا مسیر نصب مستندشده نگه دارید؛ مجوز، نسخه، منبع و checksum را ثبت کنید.
2. وابستگی‌های Adapter را از requirements اصلی NOVA جدا کنید.
3. یک config و manifest مستقل با نسخه و capabilityها بسازید.
4. ورودی و خروجی را به JSON-compatible mapping نرمال کنید؛ جزئیات اختصاصی ابزار نباید به Core نشت کند.
5. timeout، cancellation، خطاهای upstream و healthcheck را مدیریت کنید.
6. مسیر فایل‌ها، دسترسی شبکه و اجرای فرایند را محدود کنید. عملیات حساس باید از Permission Manager عبور کند.
7. برای پروژه خارجی غیرقابل اعتماد، فرایند/محیط ایزولهٔ سیستم‌عامل به کار ببرید؛ import مستقیم کد ناشناس sandbox نیست.
8. تست قرارداد و integration test مستقل اضافه کنید.

## الگوی پیشنهادی

از `adapters/adapter_template.py` کپی بگیرید. این فایل عمداً `NotImplementedError` دارد تا با قابلیت واقعی اشتباه نشود. ماژول Adapter را از طریق یک Plugin کوچک به Tool Registry معرفی کنید؛ در نتیجه Core نیازی به تغییر ندارد.
