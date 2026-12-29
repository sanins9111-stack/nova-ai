# Research Adapter

اتصال به ابزار تحقیق چندمرحله‌ای آماده؛ موتور تحقیق یا orchestration خارجی در این نسخه وجود ندارد.

Status: **PLACEHOLDER — no production integration is implemented.**

Implement a dedicated adapter that follows `interfaces/adapter_interface.py`, includes its own manifest/config/dependencies, reports health, and returns normalized input/output objects. Keep third-party code outside `core/`.
