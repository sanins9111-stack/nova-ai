# Model Management Adapter

جایگاه مدیریت/نصب/حذف مدل‌های Ollama و سیاست‌های حافظه. هسته فقط مدل‌های پیکربندی‌شده را فهرست و unload می‌کند.

Status: **PLACEHOLDER — no production integration is implemented.**

Implement a dedicated adapter that follows `interfaces/adapter_interface.py`, includes its own manifest/config/dependencies, reports health, and returns normalized input/output objects. Keep third-party code outside `core/`.
