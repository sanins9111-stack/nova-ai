from sdk import NovaPlugin, ToolDefinition

def calculate(data, context):
    a, b, op = float(data["a"]), float(data["b"]), data["operation"]
    if op == "add": result = a + b
    elif op == "subtract": result = a - b
    elif op == "multiply": result = a * b
    elif op == "divide":
        if b == 0: raise ValueError("تقسیم بر صفر مجاز نیست")
        result = a / b
    else: raise ValueError("عملیات ناشناخته")
    return {"result": result}

class Calculator(NovaPlugin):
    def register(self, context):
        context.register_tool(ToolDefinition(
            id="sample.calculator.calculate", plugin_id=context.plugin_id,
            description="محاسبه چهار عمل اصلی روی دو عدد",
            handler=calculate, input_schema={
                "type":"object","required":["a","b","operation"],
                "properties":{"a":{"type":"number"},"b":{"type":"number"},
                              "operation":{"type":"string","enum":["add","subtract","multiply","divide"]}}}))
def create_plugin(context): return Calculator()
