# Coding Adapter

جایگاه اتصال ابزارهای توسعه و اجرای ایمن کد؛ Coder فعلاً فقط از Ollama پاسخ متنی می‌گیرد و کد را اجرا نمی‌کند.

Status: **PLACEHOLDER — no production integration is implemented.**

Implement a dedicated adapter that follows `interfaces/adapter_interface.py`, includes its own manifest/config/dependencies, reports health, and returns normalized input/output objects. Keep third-party code outside `core/`.
