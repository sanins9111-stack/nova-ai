# راهنمای توسعه Plugin

## ساختار

```text
plugins/my_plugin/
├── plugin.yaml
├── plugin.py
├── config.yaml
├── requirements.txt
└── README.md
```

## Manifest

تمام فیلدهای `name`, `id`, `version`, `description`, `repository`, `license`, `entrypoint`, `dependencies`, `capabilities`, `permissions`, `enabled` اجباری‌اند. نسخه باید `major.minor.patch` باشد. `repository` می‌تواند برای افزونه خصوصی/محلی null باشد.

نمونه کامل در `plugins/example_plugin/plugin.yaml` و JSON Schema در `schemas/plugin-manifest.schema.json` موجود است.

## Entry point

`entrypoint` با قالب `plugin.py:create_plugin` نوشته می‌شود. factory یک شیء دارای متد `register(context)` می‌سازد. تنظیمات مستقل افزونه از `config.yaml` امن خوانده شده و همراه `plugin_dir` به context داده می‌شود. ابزارها با `context.register_tool(ToolDefinition(...))` ثبت می‌شوند.

هر ToolDefinition شامل شناسه یکتا، plugin_id، توضیح، handler، مجوزهای موردنیاز و JSON input schema اختیاری است. شناسه ابزار را namespaced انتخاب کنید؛ مانند `vendor.feature.action`.

## وابستگی و به‌روزرسانی

وابستگی‌ها در requirements افزونه مشخص و به‌صورت دستی نصب می‌شوند. NOVA وابستگی‌ها را خودکار نصب نمی‌کند. برای به‌روزرسانی، نسخه جدید افزونه را جایگزین کنید، Manifest و سازگاری قرارداد را بررسی و تست‌ها را اجرا کنید. برای حذف، افزونه را از `configs/plugins.yaml` غیرفعال و پوشه آن را حذف کنید.

## فعال‌سازی

فعال بودن Manifest و مقدار `configs/plugins.yaml` باید هر دو true باشند. برای خاموش کردن افزونه مقدار override را false کنید.

## مجوزها

افزونه فقط می‌تواند مجوزهایی را در `permissions` Manifest اعلام کند. هر Tool نیز باید subset همان مجوزها را درخواست کند. علاوه بر آن، هر مجوز باید در `configs/permissions.yaml` با `allowed: true` فعال شده باشد. عملیات حساس باید `require_confirmation: true` داشته باشند. در حالت پیش‌فرض همه دسترسی‌های سیستمی رد می‌شوند.

**هشدار:** بارگذاری یک افزونه Python به معنای اجرای کد آن در فرایند NOVA است. صرفاً افزونه‌های مورد اعتماد را فعال کنید. در نسخه فعلی sandbox واقعی یا محدودسازی سطح سیستم‌عامل وجود ندارد.
