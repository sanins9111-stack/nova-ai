# راهنمای فارسی ساخت افزونه برای NOVA

## مسیر نصب
در ویندوز مسیر پایدار افزونه‌ها:
`%LOCALAPPDATA%\\NOVA_AI\\plugins\\`
می‌توانید یک پوشهٔ `plugins` کنار فایل اجرایی/پوشهٔ نصب هم داشته باشید. NOVA در شروع و با دکمهٔ «بروزرسانی افزونه‌ها» این مسیرها را اسکن می‌کند.

## ساختار
```text
my_plugin/
  plugin.json
  main.py
  requirements.txt
  README.md
```

نمونهٔ حداقلی `plugin.json`:
```json
{
  "id": "vendor.my_tool",
  "name": "ابزار من",
  "description": "شرح کوتاه",
  "version": "1.0.0",
  "nova_version": ">=0.3.0",
  "entrypoint": "main.py:create_plugin",
  "dependencies": [],
  "permissions": [],
  "tools": [
    {
      "id": "vendor.my_tool.run",
      "description": "اجرای ابزار",
      "input": {"type":"object","properties":{"text":{"type":"string"}},"required":["text"]},
      "output": {"type":"object"}
    }
  ]
}
```

## پیاده‌سازی ابزار
`main.py` باید تابع کارخانهٔ معرفی‌شده در entrypoint را داشته باشد. ابزار را از طریق SDK ثبت کنید:
```python
from sdk import NovaPlugin, ToolDefinition

def run_tool(data, context):
    return {"result": data["text"].upper()}

class MyPlugin(NovaPlugin):
    def register(self, context):
        context.register_tool(ToolDefinition(
            id="vendor.my_tool.run",
            plugin_id=context.plugin_id,
            description="تبدیل متن به حروف بزرگ",
            handler=run_tool,
            input_schema={"type":"object","required":["text"],
                          "properties":{"text":{"type":"string"}}}
        ))

def create_plugin(context):
    return MyPlugin()
```

## نصب و فعال‌سازی
۱. پوشهٔ افزونه را ZIP کنید؛ خود پوشه باید در ریشهٔ ZIP باشد.
۲. از صفحهٔ افزونه‌ها «افزودن ZIP» را بزنید یا پوشه را در مسیر خارجی کپی کنید.
۳. «بروزرسانی افزونه‌ها» را بزنید.
۴. کد را بررسی کنید و فقط در صورت اعتماد، فعال‌سازی را انتخاب کنید.
۵. پس از فعال‌سازی، ابزار در Tool Registry ظاهر می‌شود و Planner آن را در فهرست ابزارها دریافت می‌کند.

## دسترسی‌ها و امنیت
مجوزهای شناخته‌شده شامل `filesystem.read`, `filesystem.write`, `network.access`, `process.execute`, `user_data.access`, `nova.tools` و `system.info` هستند. افزونه فقط می‌تواند مجوزهایی را اعلام کند که در سیاست NOVA تعریف شده‌اند؛ PermissionManager هنگام اجرای ابزار، سیاست و تأیید کاربر را بررسی می‌کند.

**هشدار مهم:** افزونهٔ Python کد اجرایی دلخواه است و در نسخهٔ فعلی داخل همان پردازش Backend با هویت ویندوز کاربر اجرا می‌شود. PermissionManager فراخوانی ابزارها را کنترل می‌کند، اما sandbox سیستم‌عامل نیست و مانع side effect کد هنگام import یا دور زدن APIهای داخلی Python نمی‌شود. افزونهٔ ناشناس/غیرقابل‌اعتماد را فعال نکنید. برای امنیت قوی‌تر باید اجرای افزونه به worker جداگانه با محدودیت OS و IPC محدود منتقل شود.

## وابستگی‌ها و Runtime
در این مرحله NOVA وابستگی‌های افزونه را خودکار نصب نمی‌کند. افزونه‌ای که dependency آن در Runtime بسته‌بندی‌شدهٔ NOVA موجود نباشد، هنگام فعال‌سازی خطای روشن می‌دهد. نصب requirements.txt در Python اصلی NOVA عمداً انجام نمی‌شود تا محیط هسته خراب نشود. Python Runtime مستقل و venv ایزوله برای هر افزونه در این نسخه هنوز پیاده‌سازی/همراه نصاب نشده است؛ بنابراین شرط اجرای افزونه‌های دلخواه دارای dependency بدون Python نصب‌شده هنوز کامل نیست.
