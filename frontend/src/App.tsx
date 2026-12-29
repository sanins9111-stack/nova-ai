import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import {
  Activity, Archive, ArrowUp, Code2, Copy, FilePlus2, Globe2, Menu,
  MessageSquare, Moon, MoreHorizontal, PanelLeftClose, Plus, RefreshCw,
  Search, Settings, Shield, SlidersHorizontal, Sparkles, Square, Sun,
  Trash2, Workflow, Zap, Check, ChevronDown, Pencil, Network, Server, Terminal,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import "katex/dist/katex.min.css";

type Conversation = { id: string; title: string; updated_at: string };
type Message = {
  id?: string;
  role: "user" | "assistant" | "system";
  content: string;
  model?: string;
  route?: string;
  reason?: string;
};
type BackendConfig = { baseUrl: string; token: string };
type PermissionRequest = { id: string; tool_id: string; permission: string; reason: string };
type Page = "chat" | "models" | "memory" | "plugins" | "mcp" | "settings" | "logs";

const DEV_API = import.meta.env.VITE_API_URL || "http://127.0.0.1:8765";

export default function App() {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [currentId, setCurrentId] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [modelMode, setModelMode] = useState("auto");
  const [dark, setDark] = useState(true);
  const [sidebar, setSidebar] = useState(true);
  const [page, setPage] = useState<Page>("chat");
  const [status, setStatus] = useState<any>({});
  const [pluginItems, setPluginItems] = useState<any[]>([]);
  const [pluginTools, setPluginTools] = useState<any[]>([]);
  const [pluginCapabilities, setPluginCapabilities] = useState<Record<string, any>>({});
  const [pluginBusy, setPluginBusy] = useState(false);
 
  const [mcpServers, setMcpServers] = useState<any[]>([]);
  const [mcpBusy, setMcpBusy] = useState(false);
  const [mcpRuntime, setMcpRuntime] = useState<any>({});
  const [mcpJsonConfig, setMcpJsonConfig] = useState(`{
  "mcpServers": {
    "local-python-server": {
      "name": "Local Python MCP",
      "transport": "stdio",
      "runtime": "python",
      "command": "python",
      "args": ["server.py"],
      "cwd": "C:/path/to/server",
      "permissions": [],
      "timeout_seconds": 30,
      "autostart": false
    }
  }
}`);
  const [mcpLogs, setMcpLogs] = useState<Record<string, string[]>>({});
  const [mcpProjectReview, setMcpProjectReview] = useState<any | null>(null);
  const [mcpProjectConfig, setMcpProjectConfig] = useState("{}");
  const [search, setSearch] = useState("");
  const [prefs, setPrefs] = useState({ context_messages: 16, num_ctx: 4096, num_predict: 1024, data_dir: "" });
  const [logs, setLogs] = useState<string[]>([]);
  const [notice, setNotice] = useState("");
  const [modelList, setModelList] = useState<string[]>([]);
  const [modelRoles, setModelRoles] = useState<{ planner: string; executor: string }>({ planner: "", executor: "" });
  const [permissionRequest, setPermissionRequest] = useState<PermissionRequest | null>(null);
  const [permissionBusy, setPermissionBusy] = useState(false);
  const backend = useRef<BackendConfig>({ baseUrl: DEV_API, token: "" });
  const abort = useRef<AbortController | null>(null);
  const requestId = useRef("");
  const bottom = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  async function apiFetch(path: string, init: RequestInit = {}) {
    const headers = new Headers(init.headers || {});
    if (backend.current.token) headers.set("Authorization", `Bearer ${backend.current.token}`);
    return fetch(`${backend.current.baseUrl}${path}`, { ...init, headers });
  }

  async function loadPlugins() {
    try {
      const response = await apiFetch("/api/plugins/refresh", { method: "POST" });
      if (!response.ok) throw new Error(await response.text());
      const data = await response.json();
      setPluginItems(data.plugins || []);
      setPluginTools(data.tools || []);
      const permissionResponse = await apiFetch("/api/plugins/permissions");
      if (permissionResponse.ok) {
        const permissionData = await permissionResponse.json();
        setPluginCapabilities(permissionData.capabilities || {});
      }
    } catch (error) {
      setNotice(`دریافت افزونه‌ها ناموفق بود: ${String(error)}`);
    }
  }

  async function changePlugin(id: string, action: "enable" | "disable" | "delete") {
    if (action === "delete" && !window.confirm("این افزونه و فایل‌های آن حذف شود؟")) return;
    if (action === "enable" && !window.confirm("هشدار امنیتی: کد Python افزونه با دسترسی حساب ویندوز شما و خارج از sandbox اجرا می‌شود. فقط اگر به منبع افزونه اعتماد دارید، فعال کنید. ادامه؟")) return;
    setPluginBusy(true);
    try {
      const response = action === "delete"
        ? await apiFetch(`/api/plugins/${encodeURIComponent(id)}`, { method: "DELETE" })
        : await apiFetch(`/api/plugins/${encodeURIComponent(id)}/${action}`, { method: "POST" });
      if (!response.ok) throw new Error(await response.text());
      await loadPlugins();
      setNotice(action === "enable" ? "افزونه فعال شد." : action === "disable" ? "افزونه غیرفعال شد." : "افزونه حذف شد.");
    } catch (error) {
      setNotice(`عملیات افزونه ناموفق بود: ${String(error)}`);
    } finally { setPluginBusy(false); }
  }

  async function installPlugin(file?: File) {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".zip")) {
      setNotice("فقط فایل ZIP افزونه پذیرفته می‌شود.");
      return;
    }
    setPluginBusy(true);
    try {
      const response = await apiFetch("/api/plugins/install", {
        method: "PUT",
        headers: { "Content-Type": "application/zip" },
        body: file,
      });
      if (!response.ok) throw new Error(await response.text());
      await loadPlugins();
      setNotice("افزونه نصب شد؛ برای اجرای کد آن، دکمه فعال‌سازی را بزنید.");
    } catch (error) {
      setNotice(`نصب افزونه ناموفق بود: ${String(error)}`);
    } finally { setPluginBusy(false); }
  }

  async function togglePluginCapability(name: string, allowed: boolean) {
    const prompt = allowed
      ? "این مجوز به افزونه‌ها داده شود؟ اجرای ابزار همچنان نیازمند تأیید جداگانه است."
      : "این مجوز برای همه افزونه‌ها لغو شود؟";
    if (!window.confirm(prompt)) return;
    try {
      const response = await apiFetch(`/api/plugins/permissions/${encodeURIComponent(name)}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ allowed, require_confirmation: true }),
      });
      if (!response.ok) throw new Error(await response.text());
      await loadPlugins();
    } catch (error) { setNotice(`تغییر مجوز ناموفق بود: ${String(error)}`); }
  }

  async function openPluginFolder() {
    try {
      const response = await apiFetch("/api/plugins/open-folder", { method: "POST" });
      if (!response.ok) throw new Error(await response.text());
    } catch (error) { setNotice(`باز کردن پوشه افزونه‌ها ناموفق بود: ${String(error)}`); }
  }


  async function loadMcpManager() {
    try {
      const pair = await Promise.all([apiFetch("/api/mcp/runtime"), apiFetch("/api/mcp/servers")]);
      if (!pair[0].ok) throw new Error(await pair[0].text());
      if (!pair[1].ok) throw new Error(await pair[1].text());
      const runtimeData = await pair[0].json();
      const serverData = await pair[1].json();
      setMcpRuntime(runtimeData);
      setMcpServers(serverData.servers || []);
      setPluginTools(serverData.tools || []);
    } catch (error) {
      setMcpRuntime({});
      setNotice("MCP Manager در دسترس نیست؛ ابتدا افزونهٔ NOVA MCP Manager را فعال کنید. " + String(error));
    }
  }

  async function importMcpJsonConfig() {
    let payload: any;
    try { payload = JSON.parse(mcpJsonConfig); }
    catch (error) { setNotice("JSON تنظیمات MCP معتبر نیست: " + String(error)); return; }
    setMcpBusy(true);
    try {
      const response = await apiFetch("/api/mcp/servers/import-config", {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      });
      if (!response.ok) throw new Error(await response.text());
      const data = await response.json();
      await loadMcpManager();
      setNotice((data.added?.length || 0) + " پیکربندی سرور MCP ذخیره شد؛ هیچ سروری هنوز اجرا نشده است.");
    } catch (error) { setNotice("واردکردن تنظیمات MCP ناموفق بود: " + String(error)); }
    finally { setMcpBusy(false); }
  }

  async function connectMcpServer(server: any) {
    const command = server.transport === "stdio"
      ? String(server.config?.command || "") + " " + (server.config?.args || []).join(" ")
      : String(server.config?.url || "");
    const permissions = (server.permissions || []).join("، ") || "بدون مجوز اضافی";
    const prompt = "اجرای/اتصال سرور MCP «" + server.name + "» تأیید شود؟\n\nTransport: " +
      server.transport + "\nCommand/URL: " + command + "\nPermissions: " + permissions +
      "\n\nکد سرور با هویت همین کاربر سیستم اجرا خواهد شد.";
    if (!window.confirm(prompt)) return;
    setMcpBusy(true);
    try {
      const response = await apiFetch("/api/mcp/servers/" + encodeURIComponent(server.id) + "/connect", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirmed: true }),
      });
      if (!response.ok) throw new Error(await response.text());
      const data = await response.json();
      setNotice("اتصال برقرار شد؛ " + (data.server?.tool_count ?? 0) + " ابزار در Tool Registry ثبت شد.");
      await loadMcpManager();
    } catch (error) {
      setNotice("اتصال MCP ناموفق بود: " + String(error));
      await loadMcpManager();
    } finally { setMcpBusy(false); }
  }

  async function mcpServerAction(serverId: string, action: "disconnect" | "restart" | "test" | "delete" | "logs") {
    if (action === "delete" && !window.confirm("تنظیمات این سرور، فایل پروژهٔ واردشده و Runtime مخصوص آن حذف شود؟")) return;
    if (action === "restart" && !window.confirm("سرور متوقف و دوباره اجرا شود؟")) return;
    setMcpBusy(true);
    try {
      let response: Response;
      if (action === "logs") {
        response = await apiFetch("/api/mcp/servers/" + encodeURIComponent(serverId) + "/logs");
      } else {
        const method = action === "delete" ? "DELETE" : "POST";
        response = await apiFetch("/api/mcp/servers/" + encodeURIComponent(serverId) + "/" + action, {
          method,
          ...(action === "restart" ? {
            headers: { "Content-Type": "application/json" }, body: JSON.stringify({ confirmed: true })
          } : {}),
        });
      }
      if (!response.ok) throw new Error(await response.text());
      const data = await response.json();
      if (action === "logs") setMcpLogs((old) => ({ ...old, [serverId]: data.lines || [] }));
      else if (action === "test") setNotice(data.ok ? "آزمون MCP موفق بود." : "آزمون MCP: " + (data.message || "ناموفق"));
      else setNotice(action === "disconnect" ? "سرور قطع شد و ابزارهای آن از Registry حذف شدند."
        : action === "restart" ? "سرور دوباره راه‌اندازی شد." : "سرور حذف شد.");
      await loadMcpManager();
    } catch (error) { setNotice("عملیات MCP ناموفق بود: " + String(error)); }
    finally { setMcpBusy(false); }
  }

  async function setMcpEnabled(serverId: string, enabled: boolean) {
    try {
      const response = await apiFetch("/api/mcp/servers/" + encodeURIComponent(serverId) + "/enabled", {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled }),
      });
      if (!response.ok) throw new Error(await response.text());
      await loadMcpManager();
      setNotice(enabled ? "سرور فعال شد؛ برای اجرا، اتصال و تأیید را انتخاب کنید." : "سرور غیرفعال شد و ابزارهای آن از Registry حذف شدند.");
    } catch (error) { setNotice("تغییر وضعیت سرور ناموفق بود: " + String(error)); }
  }
  async function setMcpAutostart(serverId: string, enabled: boolean) {
    try {
      const response = await apiFetch("/api/mcp/servers/" + encodeURIComponent(serverId) + "/autostart", {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled }),
      });
      if (!response.ok) throw new Error(await response.text());
      await loadMcpManager();
    } catch (error) { setNotice("ذخیرهٔ اجرای خودکار ناموفق بود: " + String(error)); }
  }

  async function importMcpProjectZip(file?: File) {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".zip")) {
      setNotice("فقط ZIP پروژهٔ MCP پذیرفته می‌شود."); return;
    }
    setMcpBusy(true);
    try {
      const response = await apiFetch("/api/mcp/projects/import-zip", {
        method: "PUT", headers: { "Content-Type": "application/zip" }, body: file,
      });
      if (!response.ok) throw new Error(await response.text());
      const data = await response.json();
      setMcpProjectReview(data);
      const suggestion = data.suggestions?.[0] || {
        id: String(data.project_name || "imported-mcp").toLowerCase().replace(/[^a-z0-9_.-]+/g, "-"),
        name: data.project_name || "Imported MCP project", transport: "stdio",
        runtime: data.detected_python_mcp ? "python" : "system",
        command: data.detected_python_mcp ? "python" : "", args: [], cwd: data.source_dir,
        permissions: [], autostart: false,
      };
      delete suggestion.source_dir;
      setMcpProjectConfig(JSON.stringify(suggestion, null, 2));
      setNotice("ZIP فقط استخراج و تحلیل شد؛ هیچ کد یا وابستگی اجرا/نصب نشده است.");
    } catch (error) { setNotice("بررسی ZIP ناموفق بود: " + String(error)); }
    finally { setMcpBusy(false); }
  }

  async function configureImportedMcpProject() {
    if (!mcpProjectReview) return;
    let config: any;
    try { config = JSON.parse(mcpProjectConfig); }
    catch (error) { setNotice("JSON پیکربندی پروژه معتبر نیست: " + String(error)); return; }
    setMcpBusy(true);
    try {
      const response = await apiFetch("/api/mcp/projects/" + encodeURIComponent(mcpProjectReview.source_id) + "/configure", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ config }),
      });
      if (!response.ok) throw new Error(await response.text());
      setMcpProjectReview(null);
      await loadMcpManager();
      setNotice("پیکربندی سرور ثبت شد. برای اجرا، دکمهٔ اتصال و تأیید را انتخاب کنید.");
    } catch (error) { setNotice("ثبت پیکربندی پروژه ناموفق بود: " + String(error)); }
    finally { setMcpBusy(false); }
  }

  async function installMcpDependencies(server: any) {
    const prompt = "وابستگی‌های Python برای «" + server.name + "» در Runtime جداگانه نصب شوند؟\\n\\n" +
      "این کار به اینترنت و مجوز process.execute نیاز دارد؛ ابتدا requirements.txt را بررسی کنید.";
    if (!window.confirm(prompt)) return;
    setMcpBusy(true);
    try {
      const response = await apiFetch("/api/mcp/servers/" + encodeURIComponent(server.id) + "/install-dependencies", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirmed: true }),
      });
      if (!response.ok) throw new Error(await response.text());
      setNotice("وابستگی‌ها در Runtime مستقل این سرور نصب شدند.");
      await loadMcpManager();
    } catch (error) { setNotice("نصب وابستگی‌ها ناموفق بود: " + String(error)); }
    finally { setMcpBusy(false); }
  }

  async function loadStatus() {
    try {
      const [conversationResponse, statusResponse] = await Promise.all([
        apiFetch("/api/conversations"),
        apiFetch("/api/status"),
      ]);
      if (!conversationResponse.ok || !statusResponse.ok) throw new Error("Backend request failed");
      const [items, state] = await Promise.all([conversationResponse.json(), statusResponse.json()]);
      setConversations(items);
      setStatus(state);
      if (state.configured_models) setModelRoles(state.configured_models);
      if (!currentId && items[0]) await openConversation(items[0].id);
    } catch (error) {
      setStatus({ ollama_connected: false, ollama_error: String(error) });
    }
  }

  async function openConversation(id: string) {
    setCurrentId(id);
    try {
      const response = await apiFetch(`/api/conversations/${id}/messages`);
      if (!response.ok) throw new Error(await response.text());
      setMessages(await response.json());
    } catch {
      setMessages([]);
    }
  }

  async function createConversation() {
    const response = await apiFetch("/api/conversations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    if (!response.ok) throw new Error(await response.text());
    const conversation = await response.json();
    setConversations((old) => [conversation, ...old]);
    setCurrentId(conversation.id);
    setMessages([]);
    setPage("chat");
    input.current?.focus();
  }

  async function renameConversation(id: string) {
    const current = conversations.find((item) => item.id === id);
    if (!current) return;
    const title = window.prompt("عنوان جدید گفتگو:", current.title)?.trim();
    if (!title || title === current.title) return;
    const response = await apiFetch(`/api/conversations/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    });
    if (!response.ok) {
      setNotice(`تغییر نام گفتگو انجام نشد: ${await response.text()}`);
      return;
    }
    setConversations((old) => old.map((item) => item.id === id ? { ...item, title } : item));
    setNotice("عنوان گفتگو تغییر کرد.");
  }

  async function deleteConversation(id: string) {
    if (!window.confirm("این گفتگو حذف شود؟")) return;
    const response = await apiFetch(`/api/conversations/${id}`, { method: "DELETE" });
    if (!response.ok) throw new Error(await response.text());
    setConversations((old) => old.filter((item) => item.id !== id));
    if (currentId === id) {
      setCurrentId("");
      setMessages([]);
    }
  }

  async function send() {
    const text = draft.trim();
    if (!text || busy) return;
    let conversationId = currentId;
    try {
      if (!conversationId) {
        const response = await apiFetch("/api/conversations", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
        });
        if (!response.ok) throw new Error(await response.text());
        const conversation = await response.json();
        conversationId = conversation.id;
        setCurrentId(conversationId);
        setConversations((old) => [conversation, ...old]);
      }
    } catch (error) {
      setNotice(`خطا در ایجاد گفتگو: ${String(error)}`);
      return;
    }

    setDraft("");
    setNotice("");
    setBusy(true);
    setMessages((old) => [...old, { role: "user", content: text }, { role: "assistant", content: "" }]);
    const controller = new AbortController();
    abort.current = controller;
    const id = crypto.randomUUID();
    requestId.current = id;

    try {
      const response = await apiFetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          conversation_id: conversationId,
          message: text,
          model_mode: modelMode,
          request_id: id,
        }),
        signal: controller.signal,
      });
      if (!response.ok) throw new Error(await response.text());
      if (!response.body) throw new Error("Streaming is unavailable in this WebView.");

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let answer = "";
      let metadata: Partial<Message> = {};
      let finished = false;

      const applyEvent = (event: any) => {
        if (event.type === "meta") {
          metadata = { ...metadata, ...event };
        } else if (event.type === "token") {
          answer += event.content;
          setMessages((old) => {
            const next = [...old];
            next[next.length - 1] = { role: "assistant", content: answer, ...metadata };
            return next;
          });
        } else if (event.type === "error") {
          throw new Error(event.message);
        } else if (event.type === "done") {
          metadata = { ...metadata, ...event };
          finished = true;
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split("\n\n");
        buffer = frames.pop() || "";
        for (const frame of frames) {
          const line = frame.split("\n").find((item) => item.startsWith("data: "));
          if (line) applyEvent(JSON.parse(line.slice(6)));
        }
      }
      buffer += decoder.decode();
      if (buffer.trim()) {
        const line = buffer.split("\n").find((item) => item.startsWith("data: "));
        if (line) applyEvent(JSON.parse(line.slice(6)));
      }
      if (!finished && !controller.signal.aborted) throw new Error("Connection ended before NOVA completed the response.");
      setMessages((old) => {
        const next = [...old];
        next[next.length - 1] = { role: "assistant", content: answer, ...metadata };
        return next;
      });
      await loadStatus();
    } catch (error: any) {
      if (error?.name !== "AbortError") {
        setMessages((old) => {
          const next = [...old];
          next[next.length - 1] = { role: "assistant", content: `**خطا:** ${error?.message || String(error)}` };
          return next;
        });
      }
    } finally {
      setBusy(false);
      abort.current = null;
      requestId.current = "";
    }
  }

  async function stop() {
    if (requestId.current) {
      await apiFetch(`/api/chat/stop/${requestId.current}`, { method: "POST" }).catch(() => undefined);
    }
    abort.current?.abort();
  }

  async function saveModelRoles() {
    try {
      const response = await apiFetch("/api/models/roles", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(modelRoles),
      });
      if (!response.ok) throw new Error(await response.text());
      const data = await response.json();
      setModelRoles(data.configured);
      setStatus((old: any) => ({ ...old, configured_models: data.configured }));
      setNotice("انتخاب نقش‌های مدل ذخیره شد.");
    } catch (error) {
      setNotice(`ذخیرهٔ مدل‌ها انجام نشد: ${String(error)}`);
    }
  }

  async function decidePermission(approved: boolean) {
    if (!permissionRequest || permissionBusy) return;
    setPermissionBusy(true);
    try {
      const response = await apiFetch(`/api/permissions/${permissionRequest.id}/decision`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approved }),
      });
      if (!response.ok) throw new Error(await response.text());
      setPermissionRequest(null);
      if (!approved) setNotice("درخواست مجوز رد شد و عملیات متوقف می‌شود.");
    } catch (error) {
      setNotice(`ثبت تصمیم مجوز انجام نشد: ${String(error)}`);
    } finally {
      setPermissionBusy(false);
    }
  }

  async function saveSettings() {
    try {
      const response = await apiFetch("/api/settings", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          context_messages: prefs.context_messages,
          num_ctx: prefs.num_ctx,
          num_predict: prefs.num_predict,
        }),
      });
      if (!response.ok) throw new Error(await response.text());
      setPrefs(await response.json());
      setNotice("تنظیمات ذخیره شد.");
    } catch (error) {
      setNotice(`ذخیره تنظیمات انجام نشد: ${String(error)}`);
    }
  }

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    const boot = async () => {
      try {
        if ((window as any).__TAURI_INTERNALS__) {
          backend.current = await invoke<BackendConfig>("get_backend_config");
        }
        await loadStatus();
        if (alive) {
          timer = window.setInterval(() => {
            apiFetch("/api/status").then((response) => response.json()).then(setStatus)
              .catch(() => setStatus({ ollama_connected: false }));
          }, 12000);
        }
      } catch (error) {
        setStatus({ ollama_connected: false, ollama_error: String(error) });
      }
    };
    void boot();
    return () => {
      alive = false;
      if (timer !== undefined) window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    if (!busy && !mcpBusy) {
      setPermissionRequest(null);
      return;
    }
    let alive = true;
    const poll = async () => {
      try {
        const response = await apiFetch("/api/permissions/pending");
        if (!response.ok) return;
        const data = await response.json();
        if (alive) setPermissionRequest(data.pending?.[0] || null);
      } catch {
        // A temporary poll failure must not grant or deny an operation.
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 650);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [busy, mcpBusy]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  useEffect(() => {
    if (page === "settings") {
      apiFetch("/api/settings").then((response) => response.json()).then(setPrefs).catch(() => undefined);
    } else if (page === "logs") {
      apiFetch("/api/logs").then((response) => response.json()).then((data) => setLogs(data.lines || []))
        .catch(() => setLogs([]));
    } else if (page === "plugins") {
      void loadPlugins();
    } else if (page === "mcp") {
      void loadMcpManager();
    } else if (page === "models") {
      apiFetch("/api/models").then((response) => response.json()).then((data) => {
        setModelList(data.installed || []);
        setModelRoles(data.configured || { planner: "", executor: "" });
      }).catch(() => setModelList([]));
    }
  }, [page]);

  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        void createConversation();
      }
    };
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, []);

  const filtered = conversations.filter((item) => item.title.toLowerCase().includes(search.toLowerCase()));
  const pageName: Record<Page, string> = {
    chat: "گفتگو",
    models: "مدیریت مدل‌ها",
    memory: "حافظه",
    plugins: "افزونه‌ها",
    mcp: "مدیریت MCP",
    settings: "تنظیمات",
    logs: "گزارش‌ها",
  };

  return (
    <div className={dark ? "app dark" : "app light"} dir="rtl">
      {sidebar && (
        <aside className="sidebar">
          <div className="brand">
            <div className="brand-mark"><img src="./nova-mark.svg" alt="" /></div>
            <div><b>NOVA</b><small>LOCAL INTELLIGENCE</small></div>
            <button className="icon-btn push" onClick={() => setSidebar(false)} title="بستن نوار کناری"><PanelLeftClose size={18} /></button>
          </div>
          <button className="new-chat" onClick={() => void createConversation()}><Plus size={17} /> گفتگوی جدید <span>Ctrl K</span></button>
          <div className="side-search"><Search size={15} /><input placeholder="جستجو در گفتگوها" value={search} onChange={(event) => setSearch(event.target.value)} /></div>
          <div className="side-label">فضای کاری</div>
          <button className={page === "chat" ? "nav active" : "nav"} onClick={() => setPage("chat")}><MessageSquare size={17} /> گفتگوها</button>
          <button className={page === "models" ? "nav active" : "nav"} onClick={() => setPage("models")}><Workflow size={17} /> مدیریت مدل‌ها</button>
          <button className={page === "memory" ? "nav active" : "nav"} onClick={() => setPage("memory")}><Archive size={17} /> حافظه NOVA</button>
          <button className={page === "plugins" ? "nav active" : "nav"} onClick={() => setPage("plugins")}><Zap size={17} /> افزونه‌ها</button>
          <button className={page === "mcp" ? "nav active" : "nav"} onClick={() => setPage("mcp")}><Network size={17} /> مدیریت MCP</button>
          <button className={page === "settings" ? "nav active" : "nav"} onClick={() => setPage("settings")}><SlidersHorizontal size={17} /> تنظیمات</button>
          <button className={page === "logs" ? "nav active" : "nav"} onClick={() => setPage("logs")}><Activity size={17} /> گزارش خطاها</button>

          <div className="history-head"><span>گفتگوهای اخیر</span><MoreHorizontal size={16} /></div>
          <div className="history-list">
            {filtered.map((conversation) => (
              <div key={conversation.id} className={`history-item ${currentId === conversation.id ? "selected" : ""}`}>
                <button onClick={() => { void openConversation(conversation.id); setPage("chat"); }}>
                  <MessageSquare size={15} /><span>{conversation.title}</span>
                </button>
                <button className="rename" onClick={() => void renameConversation(conversation.id)} title="تغییر نام گفتگو"><Pencil size={13} /></button>
                <button className="delete" onClick={() => void deleteConversation(conversation.id)} title="حذف گفتگو"><Trash2 size={14} /></button>
              </div>
            ))}
          </div>
          <div className="sidebar-foot">
            <div className="connection">
              <i className={status.ollama_connected ? "online" : "offline"} />
              <span>{status.ollama_connected ? "Ollama متصل است" : "Ollama در دسترس نیست"}</span>
              <span className="push muted">LOCAL</span>
            </div>
            <button className="profile" onClick={() => setPage("settings")}>
              <div className="avatar">N</div>
              <div><b>NOVA Workspace</b><small>محلی · خصوصی</small></div>
              <Settings size={17} className="push muted" />
            </button>
          </div>
        </aside>
      )}

      <main className="main">
        <header className="topbar">
          <div className="top-left">
            <button className="icon-btn" onClick={() => setSidebar(!sidebar)} title="نمایش نوار کناری"><Menu size={19} /></button>
            <div className="crumb">NOVA <span>/</span> <b>{pageName[page]}</b></div>
          </div>
          <div className="top-right">
            <div className="status-pill"><i className={status.ollama_connected ? "online" : "offline"} />{status.ollama_connected ? "Ollama آماده" : "عدم اتصال"}</div>
            <button className="icon-btn" onClick={() => setDark(!dark)} title="تغییر پوسته">{dark ? <Sun size={18} /> : <Moon size={18} />}</button>
          </div>
        </header>

        {page === "chat" ? (
          <>
            <section className="chat-scroll">
              {messages.length === 0 ? (
                <div className="welcome">
                  <div className="welcome-orb"><div className="orb-core"><Sparkles size={29} /></div></div>
                  <div className="eyebrow"><span /> YOUR PRIVATE AI ENVIRONMENT</div>
                  <h1>سلام، من <em>NOVA</em> هستم.</h1>
                  <p>فضای فکری شما، روی دستگاه خودتان.<br />چه چیزی را با هم پیش ببریم؟</p>
                  <div className="suggestions">
                    <button onClick={() => setDraft("این کد را بررسی و اشکالاتش را پیدا کن: ")}><Code2 /><b>بررسی و اصلاح کد</b><small>تحلیل، اشکال‌زدایی و توسعه</small></button>
                    <button onClick={() => setDraft("برای این ایده یک برنامه اجرایی مرحله‌ای طراحی کن: ")}><Workflow /><b>برنامه‌ریزی یک ایده</b><small>تبدیل ایده به مسیر عملی</small></button>
                    <button onClick={() => setDraft("این موضوع را عمیق و مرحله‌به‌مرحله توضیح بده: ")}><Globe2 /><b>یادگیری و پژوهش</b><small>کاوش در موضوعات پیچیده</small></button>
                  </div>
                </div>
              ) : (
                <div className="messages">
                  {messages.map((message, index) => (
                    <article key={message.id || index} className={`message ${message.role}`}>
                      <div className="msg-avatar">{message.role === "user" ? "ش" : <Sparkles size={17} />}</div>
                      <div className="msg-body">
                        <div className="msg-head">
                          <b>{message.role === "user" ? "شما" : "NOVA"}</b>
                          {message.model && <span className="model-tag">{message.model}</span>}
                          {message.route && <span className="route-tag">{message.route}</span>}
                        </div>
                        {message.reason && <small className="route-reason">{message.reason}</small>}
                        <div className="markdown"><ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]}>{message.content}</ReactMarkdown></div>
                        {message.role === "assistant" && message.content && (
                          <div className="msg-actions">
                            <button onClick={() => navigator.clipboard.writeText(message.content)}><Copy size={14} /> کپی</button>
                            <button onClick={() => setDraft(message.content)}><RefreshCw size={14} /> استفاده مجدد</button>
                          </div>
                        )}
                      </div>
                    </article>
                  ))}
                  <div ref={bottom} />
                </div>
              )}
            </section>
            <footer className="composer-wrap">
              <div className="composer">
                <textarea
                  ref={input}
                  rows={1}
                  value={draft}
                  onChange={(event) => setDraft(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" && !event.shiftKey) {
                      event.preventDefault();
                      void send();
                    }
                  }}
                  placeholder="پیام خود را برای NOVA بنویسید..."
                />
                <div className="composer-tools">
                  <div className="tools-left">
                    <div className="model-select">
                      <SlidersHorizontal size={15} />
                      <select value={modelMode} onChange={(event) => setModelMode(event.target.value)}>
                        <option value="auto">انتخاب خودکار</option>
                        <option value="planner">مدل اصلی · Planner</option>
                        <option value="executor">مدل کدنویسی · Coder</option>
                      </select>
                      <ChevronDown size={13} />
                    </div>
                  </div>
                  <div className="tools-right">
                    <span>Enter برای ارسال · Shift+Enter خط جدید</span>
                    {busy
                      ? <button className="send-btn stop" onClick={() => void stop()} title="توقف پاسخ"><Square size={15} fill="currentColor" /></button>
                      : <button className="send-btn" onClick={() => void send()} disabled={!draft.trim()} title="ارسال"><ArrowUp size={19} /></button>}
                  </div>
                </div>
              </div>
              <div className="composer-note"><Shield size={12} /> پردازش محلی · داده‌های شما از دستگاه خارج نمی‌شوند</div>
              {notice && <div className="notice">{notice}</div>}
            </footer>
          </>
        ) : (
          <section className="settings-page">
            <div className="page-title">
              <div className="eyebrow">NOVA CONTROL CENTER</div>
              <h1>{pageName[page]}</h1>
              <p>مدیریت اجزای محلی و تنظیمات محیط NOVA</p>
            </div>

            {page === "models" && (
              <>
                <div className="info-card">
                  <h3>وضعیت Ollama</h3>
                  <p>{status.ollama_connected ? "اتصال محلی برقرار است" : status.ollama_error || "اتصال برقرار نیست"}</p>
                  <button className="outline-btn" onClick={() => void loadStatus()}><RefreshCw size={15} /> بررسی مجدد</button>
                </div>
                <div className="model-grid">
                  {Object.entries(status.configured_models || {}).map(([role, name]: any) => (
                    <div className="info-card" key={role}>
                      <div className="card-icon"><Code2 /></div>
                      <span className="muted">{role === "planner" ? "مدل اصلی · Planner" : "مدل کدنویسی · Executor"}</span>
                      <select
                        className="model-role-select"
                        value={modelRoles[role as "planner" | "executor"] || name}
                        onChange={(event) => setModelRoles((old) => ({ ...old, [role]: event.target.value }))}
                        aria-label={role === "planner" ? "مدل نقش Planner" : "مدل نقش Coder"}
                      >
                        {modelList.length === 0 && <option value={name}>{name}</option>}
                        {modelList.map((model) => <option value={model} key={model}>{model}</option>)}
                        {!modelList.includes(modelRoles[role as "planner" | "executor"] || name) && (
                          <option value={modelRoles[role as "planner" | "executor"] || name}>{modelRoles[role as "planner" | "executor"] || name} · نصب‌نشده</option>
                        )}
                      </select>
                      <small>{modelList.includes(modelRoles[role as "planner" | "executor"] || name) ? "نصب‌شده در Ollama" : "در Ollama یافت نشد"}</small>
                    </div>
                  ))}
                </div>
                <div className="info-card">
                  <p>برای هر نقش می‌توانید یکی از تگ‌های از قبل نصب‌شده در Ollama را انتخاب کنید. حالت Auto در نوار گفتگو بین این دو نقش مسیریابی می‌کند.</p>
                  <button className="outline-btn" onClick={() => void saveModelRoles()}><Check size={15} /> ذخیرهٔ انتخاب مدل‌ها</button>
                </div>
                <div className="info-card">
                  <h3>وضعیت منابع سیستم</h3>
                  <p>RAM: {status.system?.ram_used_mb != null ? `${status.system.ram_used_mb} / ${status.system.ram_total_mb} MB (${status.system.ram_percent}%)` : "در دسترس نیست"}</p>
                  <p>VRAM: {status.system?.vram_used_mb != null ? `${status.system.vram_used_mb} / ${status.system.vram_total_mb} MB` : "nvidia-smi در دسترس نیست"}</p>
                  <p>ModelManager مدل‌ها را به‌صورت انحصاری بارگذاری می‌کند تا از بارگذاری هم‌زمان جلوگیری شود.</p>
                </div>
                <div className="info-card">
                  <h3>مدل‌های نصب‌شده</h3>
                  {modelList.map((name) => <div className="plugin-row" key={name}><Code2 size={16} /><b>{name}</b></div>)}
                </div>
              </>
            )}

            {page === "memory" && (
              <div className="info-card">
                <h3>حافظهٔ گفتگو</h3>
                <p>گفتگوها و پیام‌ها در پایگاه دادهٔ واقعی SQLite محلی ذخیره می‌شوند.</p>
                <p>گفتگوی فعال از پنجرهٔ Context محدودشده استفاده می‌کند. حافظهٔ معنایی بلندمدت و خلاصه‌سازی خودکار هنوز پیاده‌سازی نشده‌اند.</p>
                <p>تعداد گفتگوها: {conversations.length}</p>
                <button className="outline-btn" onClick={() => setPage("chat")}>بازگشت به گفتگوها</button>
              </div>
            )}

            {page === "plugins" && (
              <>
                <div className="info-card">
                  <h3>مدیریت افزونه‌های پویا</h3>
                  <p>افزونه‌ها از پوشهٔ خارجی کاربر بارگذاری می‌شوند و برای افزودن افزونه جدید نیازی به ساخت مجدد EXE نیست.</p>
                  <div className="plugin-row">
                    <button className="outline-btn" disabled={pluginBusy} onClick={() => void loadPlugins()}><RefreshCw size={15}/> بروزرسانی افزونه‌ها</button>
                    <button className="outline-btn" onClick={() => void openPluginFolder()}><Archive size={15}/> باز کردن پوشه</button>
                    <label className="outline-btn">افزودن ZIP<input type="file" accept=".zip,application/zip" style={{display:"none"}} disabled={pluginBusy} onChange={(e) => { void installPlugin(e.target.files?.[0]); e.currentTarget.value = ""; }}/></label>
                  </div>
                  <small>پوشهٔ اصلی: %LOCALAPPDATA%/NOVA_AI/plugins/</small>
                </div>
                {pluginItems.map((plugin) => (
                  <div className="info-card" key={plugin.id}>
                    <div className="plugin-row"><Zap size={17}/><div><b>{plugin.name} · v{plugin.version || "?"}</b><small>{plugin.id} · {plugin.description}</small></div><span className="push">{plugin.status === "active" ? "فعال" : plugin.status === "error" ? "خطا" : "غیرفعال"}</span></div>
                    {plugin.error && <p className="route-reason">خطا: {plugin.error}</p>}
                    <p>دسترسی‌ها: {(plugin.permissions || []).join("، ") || "بدون دسترسی ویژه"}</p>
                    <p>ابزارها: {(plugin.tools || []).map((tool: any) => typeof tool === "string" ? tool : tool.id).join("، ") || "—"}</p>
                    <div className="plugin-row">
                      {plugin.status === "active"
                        ? <button className="outline-btn" disabled={pluginBusy} onClick={() => void changePlugin(plugin.id,"disable")}>غیرفعال‌سازی</button>
                        : <button className="outline-btn" disabled={pluginBusy || plugin.status === "error"} onClick={() => void changePlugin(plugin.id,"enable")}>فعال‌سازی</button>}
                      <button className="outline-btn" disabled={pluginBusy} onClick={() => void changePlugin(plugin.id,"delete")}><Trash2 size={14}/> حذف</button>
                    </div>
                  </div>
                ))}
                <div className="info-card">
                  <h3>مدیریت دسترسی افزونه‌ها</h3>
                  {Object.entries(pluginCapabilities).map(([name, rule]: any) => (
                    <div className="plugin-row" key={name}>
                      <div><b>{name}</b><small>{rule.reason || "مجوز افزونه"}</small></div>
                      <button className="outline-btn" disabled={pluginBusy} onClick={() => void togglePluginCapability(name, !rule.allowed)}>
                        {rule.allowed ? "لغو دسترسی" : "اجازه دسترسی"}
                      </button>
                      <small>{rule.allowed ? "مجاز · با تأیید اجرا" : "مسدود"}</small>
                    </div>
                  ))}
                </div>
                <div className="info-card">
                  <h3>ابزارهای ثبت‌شده در Tool Registry</h3>
                  {pluginTools.map((tool) => <div className="plugin-row" key={tool.id}><Zap size={15}/><div><b>{tool.id}</b><small>{tool.description} · {tool.plugin_id}</small></div></div>)}
                </div>
                <div className="info-card">
                  <small>امنیت: کد افزونهٔ Python با هویت کاربر ویندوز و در همان پردازش Backend اجرا می‌شود؛ سیستم مجوزها فراخوانی ابزارها را کنترل می‌کند، اما sandbox سیستم‌عامل نیست. فقط افزونه‌های مورداعتماد را فعال کنید. نصب خودکار وابستگی‌ها و Python Runtime ایزوله هنوز در این نسخه پیاده‌سازی نشده است.</small>
                </div>
              </>
            )}


            {page === "mcp" && (
              <>
                <div className="info-card">
                  <div className="plugin-row">
                    <div><h3>NOVA MCP Manager</h3><small>مدیریت چند سرور MCP و ثبت پویای ابزارها در Tool Registry</small></div>
                    <span className="push">{mcpRuntime.python_runtime_available ? "Python Runtime آماده" : "Python Runtime ناموجود"}</span>
                  </div>
                  <p>داده‌ها: {mcpRuntime.data_dir || "—"}</p>
                  <p>سرورهای ذخیره‌شده: {mcpServers.length} · Node.js: {mcpRuntime.node_available ? "در دسترس" : "نصب نیست"}</p>
                  <button className="outline-btn" disabled={mcpBusy} onClick={() => void loadMcpManager()}><RefreshCw size={15}/> تازه‌سازی</button>
                </div>

                <div className="info-card settings-form">
                  <h3>افزودن سرور از طریق JSON</h3>
                  <p>فرمت رایج <code>mcpServers</code> پشتیبانی می‌شود. ذخیرهٔ JSON هیچ برنامه‌ای را اجرا نمی‌کند؛ اجرای سرور با دکمهٔ اتصال و تأیید جداگانه است.</p>
                  <textarea className="log-view" rows={12} value={mcpJsonConfig} onChange={(event) => setMcpJsonConfig(event.target.value)} spellCheck={false} />
                  <button className="outline-btn" disabled={mcpBusy} onClick={() => void importMcpJsonConfig()}><Plus size={15}/> ذخیرهٔ سرورها</button>
                </div>

                <div className="info-card">
                  <h3>واردکردن پروژهٔ MCP از ZIP</h3>
                  <p>ZIP به‌صورت امن استخراج و بررسی می‌شود؛ فرمان‌ها و وابستگی‌ها اجرا نمی‌شوند. پیکربندی پیشنهادی باید توسط کاربر بازبینی شود.</p>
                  <label className="outline-btn">انتخاب ZIP پروژه<input type="file" accept=".zip,application/zip" hidden disabled={mcpBusy} onChange={(event) => { void importMcpProjectZip(event.target.files?.[0]); event.currentTarget.value = ""; }}/></label>
                </div>

                {mcpProjectReview && (
                  <div className="info-card settings-form">
                    <h3>گزارش بررسی پروژه: {mcpProjectReview.project_name}</h3>
                    <p>فایل‌ها: {mcpProjectReview.file_count} · پروژهٔ Python MCP تشخیص داده شد: {mcpProjectReview.detected_python_mcp ? "بله" : "خیر"}</p>
                    <p>فایل‌های License: {(mcpProjectReview.license_files || []).join("، ") || "پیدا نشد؛ قبل از استفاده مجوز را جداگانه بررسی کنید."}</p>
                    {Object.entries(mcpProjectReview.license_preview || {}).map(([name, text]: any) => (
                      <div className="info-card" key={name}>
                        <b>{name}</b>
                        <pre className="log-view">{text}</pre>
                      </div>
                    ))}
                    <p>فایل‌های پیکربندی: {(mcpProjectReview.config_candidates || []).join("، ") || "پیدا نشد"}</p>
                    <p>نمونه فایل‌ها: {(mcpProjectReview.sample_files || []).slice(0, 20).join("، ")}</p>
                    <p>{mcpProjectReview.message}</p>
                    <h4>پیکربندی پیشنهادی (قبل از ذخیره و اجرا بازبینی کنید)</h4>
                    <textarea className="log-view" rows={10} value={mcpProjectConfig} onChange={(event) => setMcpProjectConfig(event.target.value)} spellCheck={false}/>
                    <div className="plugin-row">
                      <button className="outline-btn" disabled={mcpBusy} onClick={() => void configureImportedMcpProject()}><Check size={15}/> ثبت پیکربندی</button>
                      <button className="outline-btn" disabled={mcpBusy} onClick={() => setMcpProjectReview(null)}>بستن گزارش</button>
                    </div>
                  </div>
                )}

                {mcpServers.map((server) => (
                  <div className="info-card" key={server.id}>
                    <div className="plugin-row">
                      <Server size={17}/>
                      <div><b>{server.name}</b><small>{server.id} · {server.transport} · {server.server_info?.name || "Server metadata unavailable"}</small></div>
                      <span className="push">{server.status === "connected" ? "متصل" : server.status === "error" ? "خطا" : server.status === "connecting" ? "در حال اتصال" : "قطع"}</span>
                    </div>
                    {server.description && <p>{server.description}</p>}
                    {server.error && <p className="route-reason">خطا: {server.error}</p>}
                    <p>ابزارهای فعال: {server.tool_count} · مجوزها: {(server.permissions || []).join("، ") || "هیچ مجوز اضافی"}</p>
                    <label className="plugin-row">
                      <input type="checkbox" checked={!!server.enabled} disabled={mcpBusy} onChange={(event) => void setMcpEnabled(server.id, event.target.checked)}/>
                      فعال بودن سرور (برای اجرا، اتصال جداگانه لازم است)
                    </label>
                    <div className="plugin-row">
                      {server.status === "connected"
                        ? <button className="outline-btn" disabled={mcpBusy} onClick={() => void mcpServerAction(server.id, "disconnect")}>قطع اتصال</button>
                        : <button className="outline-btn" disabled={mcpBusy || !server.enabled} onClick={() => void connectMcpServer(server)}>اتصال و تأیید</button>}
                      <button className="outline-btn" disabled={mcpBusy || server.status !== "connected"} onClick={() => void mcpServerAction(server.id, "test")}>آزمون</button>
                      <button className="outline-btn" disabled={mcpBusy || server.status !== "connected"} onClick={() => void mcpServerAction(server.id, "restart")}>راه‌اندازی مجدد</button>
                      <button className="outline-btn" disabled={mcpBusy} onClick={() => void mcpServerAction(server.id, "logs")}><Terminal size={14}/> لاگ</button>
                      <button className="outline-btn" disabled={mcpBusy} onClick={() => void mcpServerAction(server.id, "delete")}><Trash2 size={14}/> حذف</button>
                    </div>
                    <label className="plugin-row">
                      <input type="checkbox" checked={!!server.autostart} disabled={mcpBusy} onChange={(event) => void setMcpAutostart(server.id, event.target.checked)}/>
                      اجرای خودکار پس از شروع NOVA (فقط پس از تأیید قبلی و مجوزهای بدون نیاز به تأیید مجدد)
                    </label>
                    {server.tools?.length > 0 && (
                      <div className="info-card">
                        <h4>ابزارهای سرور</h4>
                        {server.tools.map((tool: any) => <div className="plugin-row" key={tool.name}><Zap size={14}/><div><b>{tool.name}</b><small>{tool.description || "No description"} · {tool.tool_id}</small></div></div>)}
                      </div>
                    )}
                    {mcpLogs[server.id] && <pre className="log-view">{mcpLogs[server.id].join("\n") || "لاگی ثبت نشده است."}</pre>}
                    {server.source_dir && server.config?.runtime === "python" && (
                      <button className="outline-btn" disabled={mcpBusy || !mcpRuntime.python_runtime_available} onClick={() => void installMcpDependencies(server)}>
                        نصب وابستگی‌های Python در Runtime جداگانه
                      </button>
                    )}
                  </div>
                ))}
                <div className="info-card">
                  <h3>ابزارهای MCP ثبت‌شده در NOVA Tool Registry</h3>
                  <p>ابزارها توسط Planner قابل‌مشاهده‌اند؛ Coder نیز می‌تواند ابزار ثبت‌شده را انتخاب کند. هر فراخوانی از Permission Manager عبور می‌کند.</p>
                  {pluginTools.filter((tool) => String(tool.id).startsWith("mcp.") || tool.plugin_id === "nova.mcp.manager").map((tool) => (
                    <div className="plugin-row" key={tool.id}><Zap size={14}/><div><b>{tool.id}</b><small>{tool.description}</small></div></div>
                  ))}
                </div>
                <div className="info-card">
                  <small>امنیت: هیچ سروری هنگام واردکردن JSON/ZIP اجرا نمی‌شود. فعال‌سازی، اجرای فرمان و نصب وابستگی نیازمند تأیید کاربر و سیاست مجوز NOVA است. فرایندهای STDIO در یک پردازش جدا اجرا می‌شوند، اما sandbox سیستم‌عامل یا حساب کاربری مستقل نیستند.</small>
                </div>
              </>
            )}

            {page === "settings" && (
              <>
                <div className="info-card settings-form">
                  <h3>Context و تولید</h3>
                  <p>این مقادیر برای درخواست‌های بعدی ذخیره می‌شوند. بودجهٔ متن در هسته به‌صورت تخمینی و محافظه‌کارانه اعمال می‌شود.</p>
                  <label>تعداد پیام‌های قبلی
                    <input type="number" min={2} max={100} value={prefs.context_messages} onChange={(event) => setPrefs({ ...prefs, context_messages: Number(event.target.value) })} />
                  </label>
                  <label>Context Length · num_ctx
                    <input type="number" min={1024} max={32768} step={1024} value={prefs.num_ctx} onChange={(event) => setPrefs({ ...prefs, num_ctx: Number(event.target.value) })} />
                  </label>
                  <label>حداکثر توکن خروجی · num_predict
                    <input type="number" min={64} max={8192} step={64} value={prefs.num_predict} onChange={(event) => setPrefs({ ...prefs, num_predict: Number(event.target.value) })} />
                  </label>
                  <button className="outline-btn" onClick={() => void saveSettings()}><Check size={15} /> ذخیره تنظیمات</button>
                  <small>داده‌های کاربر: {prefs.data_dir || "در حال دریافت..."}</small>
                </div>
                <div className="info-card">
                  <h3>امنیت محلی</h3>
                  <p>Backend فقط روی 127.0.0.1 گوش می‌دهد و رابط دسکتاپ از توکن موقت دسترسی استفاده می‌کند. پورت به‌صورت پویا انتخاب می‌شود.</p>
                </div>
              </>
            )}

            {page === "logs" && (
              <div className="info-card">
                <div className="plugin-row">
                  <div><h3>گزارش‌های NOVA</h3><small>آخرین ۳۰۰ خط گزارش محلی</small></div>
                  <button className="outline-btn" onClick={() => apiFetch("/api/logs").then((response) => response.json()).then((data) => setLogs(data.lines || []))}><RefreshCw size={15} /> تازه‌سازی</button>
                </div>
                <pre className="log-view">{logs.join("\n") || "هنوز گزارشی ثبت نشده است."}</pre>
              </div>
            )}
            {notice && <div className="notice">{notice}</div>}
          </section>
        )}
      </main>
      {permissionRequest && (
        <div className="permission-backdrop" role="presentation">
          <section className="permission-dialog" role="dialog" aria-modal="true" aria-labelledby="permission-title">
            <div className="permission-icon"><Shield size={22} /></div>
            <div className="eyebrow">NOVA SECURITY GATE</div>
            <h2 id="permission-title">تأیید عملیات حساس</h2>
            <p>این افزونه برای ادامهٔ همین عملیات به مجوز شما نیاز دارد. تا تصمیم شما گرفته نشود، اجرا متوقف می‌ماند.</p>
            <dl>
              <div><dt>افزونه / ابزار</dt><dd>{permissionRequest.tool_id}</dd></div>
              <div><dt>مجوز درخواستی</dt><dd>{permissionRequest.permission}</dd></div>
              <div><dt>دلیل</dt><dd>{permissionRequest.reason}</dd></div>
            </dl>
            <div className="permission-actions">
              <button className="permission-deny" onClick={() => void decidePermission(false)} disabled={permissionBusy}>رد عملیات</button>
              <button className="permission-approve" onClick={() => void decidePermission(true)} disabled={permissionBusy}>تأیید همین عملیات</button>
            </div>
            <small>این تأیید فقط برای همین درخواست است و به‌معنای اعطای دائمی مجوز نیست.</small>
          </section>
        </div>
      )}
    </div>
  );
}
