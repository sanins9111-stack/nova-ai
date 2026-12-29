from __future__ import annotations
import tempfile, threading, unittest
from pathlib import Path
from unittest.mock import Mock
from core.conversation_store import ConversationStore
from core.executor import Executor
from core.model_manager import ModelManager
from core.router import Router
from core.tool_registry import ToolRegistry
from core.permission_manager import PermissionManager
from core.planner import Plan

class ConversationStoreTests(unittest.TestCase):
    def test_connection_context_closes_sqlite_handle(self):
        with tempfile.TemporaryDirectory() as d:
            store = ConversationStore(Path(d) / "db.sqlite3")
            with store._connect() as connection:
                connection.execute("SELECT 1").fetchone()
            with self.assertRaises(Exception):
                connection.execute("SELECT 1")

    def test_create_messages_rename_delete(self):
        with tempfile.TemporaryDirectory() as d:
            store=ConversationStore(Path(d)/"db.sqlite3")
            c=store.create_conversation()
            store.add_message(c["id"],"user","سلام")
            store.add_message(c["id"],"assistant","درود", "local-model","answer")
            self.assertEqual(len(store.get_messages(c["id"])),2)
            store.rename_conversation(c["id"],"عنوان")
            self.assertEqual(store.list_conversations()[0]["title"],"عنوان")
            store.delete_conversation(c["id"])
            self.assertEqual(store.list_conversations(),[])

class StreamingRouterTests(unittest.TestCase):
    def test_auto_answer_streams_from_planner_role(self):
        planner=Mock(); planner.create_plan.return_value=Plan(route="answer")
        planner.stream_answer.return_value=iter(["سلام"," NOVA"])
        planner.model_manager.model_roles={"planner":"qwen-main","executor":"qwen-code"}
        executor=Mock()
        router=Router(planner,executor,ToolRegistry(PermissionManager({"capabilities":{}})))
        events=list(router.stream("سلام"))
        self.assertEqual("".join(e.get("content","") for e in events),"سلام NOVA")
        self.assertEqual(events[0]["role"],"planner")
        executor.stream_task.assert_not_called()

    def test_manual_executor_uses_coder_role(self):
        planner=Mock(); planner.model_manager.model_roles={"planner":"main","executor":"coder"}
        executor=Mock(); executor.stream_task.return_value=iter(["print(1)"])
        router=Router(planner,executor,ToolRegistry(PermissionManager({"capabilities":{}})))
        events=list(router.stream("write code",model_mode="executor"))
        self.assertEqual(events[0]["model"],"coder")
        executor.stream_task.assert_called_once()


    def test_auto_coding_intent_overrides_planner_answer(self):
        planner=Mock()
        planner.create_plan.return_value=Plan(route="answer",final_answer="I can help with that")
        planner.model_manager.model_roles={"planner":"qwen3.5:9b","executor":"qwen3-coder:30b"}
        planner.model_manager.client.list_models.return_value=["qwen3.5:9b","qwen3-coder:30b"]
        executor=Mock(); executor.stream_task.return_value=iter(["print(1)"])
        router=Router(planner,executor,ToolRegistry(PermissionManager({"capabilities":{}})))
        events=list(router.stream("Please write code for a Python function"))
        self.assertEqual(events[0]["route"],"code")
        self.assertEqual(events[0]["role"],"executor")
        self.assertEqual(events[0]["model"],"qwen3-coder:30b")
        self.assertEqual("".join(e.get("content","") for e in events),"print(1)")
        executor.stream_task.assert_called_once()

    def test_auto_falls_back_when_coder_model_is_missing(self):
        planner=Mock()
        planner.create_plan.return_value=Plan(route="code",task="write a small function")
        planner.model_roles={"planner":"main","executor":"coder"}
        planner.model_manager.model_roles=planner.model_roles
        planner.model_manager.client.list_models.return_value=["main"]
        planner.stream_answer.return_value=iter(["fallback answer"])
        executor=Mock()
        router=Router(planner,executor,ToolRegistry(PermissionManager({"capabilities":{}})))
        events=list(router.stream("write a function"))
        self.assertEqual(events[0]["role"],"planner")
        self.assertEqual(events[0]["route"],"code_fallback")
        self.assertEqual(events[0]["model"],"main")
        self.assertIn("not installed",events[0]["reason"])
        self.assertEqual("".join(e.get("content","") for e in events),"fallback answer")
        executor.stream_task.assert_not_called()

    def test_executor_failure_before_first_token_reports_planner_fallback(self):
        planner=Mock()
        planner.create_plan.return_value=Plan(route="code",task="write Python code")
        planner.model_manager.model_roles={"planner":"main","executor":"coder"}
        planner.model_manager.client.list_models.return_value=["main","coder"]
        planner.stream_answer.return_value=iter(["fallback response"])
        executor=Mock()
        def fail_before_first_token(*_args, **_kwargs):
            raise RuntimeError("coder failed to load")
            yield "unreachable"
        executor.stream_task.side_effect=fail_before_first_token
        router=Router(planner,executor,ToolRegistry(PermissionManager({"capabilities":{}})))
        events=list(router.stream("write Python code"))
        done=next(event for event in events if event["type"]=="done")
        self.assertEqual(done["role"],"planner")
        self.assertEqual(done["model"],"main")
        self.assertEqual(events[1]["role"],"planner")
        self.assertEqual("".join(e.get("content","") for e in events),"fallback response")

    def test_auto_falls_back_to_executor_when_planner_fails_during_planning(self):
        planner=Mock()
        planner.create_plan.side_effect=RuntimeError("planner model failed to load")
        planner.model_manager.model_roles={"planner":"main","executor":"coder"}
        planner.model_manager.client.list_models.return_value=["main","coder"]
        executor=Mock(); executor.stream_task.return_value=iter(["coder fallback"])
        router=Router(planner,executor,ToolRegistry(PermissionManager({"capabilities":{}})))
        events=list(router.stream("Explain the idea"))
        self.assertEqual(events[0]["route"],"planner_fallback")
        self.assertEqual(events[0]["role"],"executor")
        done=next(event for event in events if event["type"]=="done")
        self.assertEqual(done["role"],"executor")
        self.assertEqual(done["model"],"coder")
        self.assertEqual("".join(e.get("content","") for e in events),"coder fallback")

    def test_manual_planner_stream_failure_can_fall_back_to_executor(self):
        planner=Mock()
        planner.model_manager.model_roles={"planner":"main","executor":"coder"}
        planner.model_manager.client.list_models.return_value=["main","coder"]
        def fail_before_first_token(*_args, **_kwargs):
            raise RuntimeError("planner inference error")
            yield "unreachable"
        planner.stream_answer.side_effect=fail_before_first_token
        executor=Mock(); executor.stream_task.return_value=iter(["executor fallback"])
        router=Router(planner,executor,ToolRegistry(PermissionManager({"capabilities":{}})))
        events=list(router.stream("A normal question",model_mode="planner"))
        done=next(event for event in events if event["type"]=="done")
        self.assertEqual(done["role"],"executor")
        self.assertEqual(done["model"],"coder")
        self.assertEqual("".join(e.get("content","") for e in events),"executor fallback")

    def test_manual_executor_uses_planner_fallback_when_coder_missing(self):
        planner=Mock()
        planner.model_manager.model_roles={"planner":"main","executor":"coder"}
        planner.model_manager.client.list_models.return_value=["main"]
        planner.stream_answer.return_value=iter(["manual fallback"])
        executor=Mock()
        router=Router(planner,executor,ToolRegistry(PermissionManager({"capabilities":{}})))
        events=list(router.stream("write code",model_mode="executor"))
        self.assertEqual(events[0]["role"],"planner")
        self.assertEqual(events[0]["route"],"answer")
        self.assertEqual("".join(e.get("content","") for e in events),"manual fallback")

    def test_coder_can_select_and_execute_a_registered_presentation_tool(self):
        import json
        planner = Mock()
        planner.create_plan.return_value = Plan(route="code", task="Create a PowerPoint")
        planner.model_manager.model_roles = {"planner": "main", "executor": "coder"}
        planner.model_manager.client.list_models.return_value = ["main", "coder"]
        planner.model_manager.chat.return_value = json.dumps({
            "route": "tool",
            "tool_name": "presentation.studio.pptx_create",
            "tool_input": {"name": "local-deck"},
        })
        planner.finalize.return_value = "Presentation was created."
        executor = Executor(planner.model_manager)
        registry = ToolRegistry(PermissionManager({"capabilities": {}}))
        calls = []
        registry.register(__import__("interfaces.plugin_interface", fromlist=["ToolDefinition"]).ToolDefinition(
            id="presentation.studio.pptx_create",
            plugin_id="nova.presentation.studio",
            description="Create a local presentation",
            handler=lambda data, _ctx: calls.append(data) or {"created": True},
            input_schema={"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}},
        ))
        router = Router(planner, executor, registry)
        events = list(router.stream("Create a PowerPoint", model_mode="executor"))
        self.assertEqual(calls, [{"name": "local-deck"}])
        self.assertEqual(events[0]["route"], "tool")
        self.assertIn("Presentation was created.", "".join(e.get("content", "") for e in events))

    def test_coding_intent_detection_supports_persian(self):
        self.assertTrue(Router.looks_like_coding_task("لطفاً این کد پایتون را اصلاح کد کن"))
        self.assertFalse(Router.looks_like_coding_task("سلام، وضعیت آب‌وهوا چطور است؟"))
        self.assertFalse(Router.looks_like_coding_task("Explain what Python is in simple terms."))


if __name__=="__main__": unittest.main()
