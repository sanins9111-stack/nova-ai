from sdk import NovaPlugin, ToolDefinition

def summary(data, context):
    import psutil
    vm = psutil.virtual_memory()
    return {"cpu_percent": psutil.cpu_percent(interval=0.2),
            "ram_total_mb": round(vm.total / 1048576),
            "ram_available_mb": round(vm.available / 1048576),
            "ram_percent": vm.percent}

class SystemInfo(NovaPlugin):
    def register(self, context):
        context.register_tool(ToolDefinition(
            id="sample.system_info.summary", plugin_id=context.plugin_id,
            description="نمایش درصد CPU و آمار کلی RAM بدون اطلاعات شخصی",
            handler=summary, permissions=("system.info",),
            input_schema={"type":"object","properties":{},"additionalProperties":False}))
def create_plugin(context): return SystemInfo()
