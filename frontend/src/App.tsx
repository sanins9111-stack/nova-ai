import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import {
  Activity, Archive, ArrowUp, Code2, Copy, FilePlus2, Globe2, Menu,
  MessageSquare, Moon, MoreHorizontal, PanelLeftClose, Plus, RefreshCw,
  Search, Settings, Shield, SlidersHorizontal, Sparkles, Square, Sun,
  Trash2, Workflow, Zap, Check, ChevronDown, Pencil, FolderOpen, Plug, Unplug, FileSearch, ShieldCheck,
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
type Page = "chat" | "models" | "memory" | "plugins" | "bridge" | "settings" | "logs";

const BRIDGE_MODE = import.meta.env.MODE === "bridge";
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
  const [page, setPage] = useState<Page>(BRIDGE_MODE ? "bridge" : "chat");
  const [status, setStatus] = useState<any>({});
  const [pluginItems, setPluginItems] = useState<any[]>([]);
  const [pluginTools, setPluginTools] = useState<any[]>([]);
  const [pluginCapabilities, setPluginCapabilities] = useState<Record<string, any>>({});
  const [pluginBusy, setPluginBusy] = useState(false);
  const [bridgeItems, setBridgeItems] = useState<any[]>([]);
  const [bridgeAnalysis, setBridgeAnalysis] = useState<any | null>(null);
  const [bridgeBusy, setBridgeBusy] = useState(false);
  const [bridgeSearch, setBridgeSearch] = useState("");
  const [bridgeModels, setBridgeModels] = useState<string[]>([]);
  const [bridgeControllerDrafts, setBridgeControllerDrafts] = useState<Record<string, string>>({});
  const [webUrl, setWebUrl] = useState("");
  const [webResult, setWebResult] = useState<any | null>(null);
  const [webSummary, setWebSummary] = useState("");
  const [webBusy, setWebBusy] = useState(false);
  const [bridgeTaskRequests, setBridgeTaskRequests] = useState<Record<string, string>>({});
  const [bridgePlans, setBridgePlans] = useState<Record<string, any>>({});
  const [bridgeResults, setBridgeResults] = useState<Record<string, any>>({});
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

  async function loadBridgeStatus() {
    try {
      const response = await apiFetch("/api/bridge/status");
      if (!response.ok) throw new Error(await response.text());
      const data = await response.json();
      setBridgeItems(data.links || []);
      const drafts: Record<string, string> = {};
      for (const item of data.links || []) drafts[item.id] = item.controller_model || "";
      setBridgeControllerDrafts(drafts);
    } catch (error) {
      setNotice(`بارگذاری NOVA Bridge ناموفق بود: ${String(error)}`);
    }
    try {
      const response = await apiFetch("/api/models");
      if (response.ok) {
        const data = await response.json();
        setBridgeModels(data.installed || []);
      } else {
        setBridgeModels([]);
      }
    } catch {
      setBridgeModels([]);
    }
  }

  async function analyzeLocalPlugin() {
    setNotice("");
    setBridgeBusy(true);
    setBridgeAnalysis(null);
    try {
      const selected = await open({ directory: true, multiple: false, title: "انتخاب پوشه پروژه برای بررسی" });
      if (!selected || Array.isArray(selected)) return;
      const response = await apiFetch("/api/bridge/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: selected }),
      });
      if (!response.ok) throw new Error(await response.text());
      setBridgeAnalysis(await response.json());
    } catch (error) {
      setNotice(`تحلیل پوشه انجام نشد: ${String(error)}`);
    } finally {
      setBridgeBusy(false);
    }
  }

  async function confirmBridgeLink() {
    if (!bridgeAnalysis?.path || bridgeBusy) return;
    setBridgeBusy(true);
    try {
      const response = await apiFetch("/api/bridge/link", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: bridgeAnalysis.path }),
      });
      if (!response.ok) throw new Error(await response.text());
      const result = await response.json();
      setBridgeAnalysis(null);
      await Promise.all([loadBridgeStatus(), loadPlugins()]);
      setNotice(result.link?.native_manifest
        ? "اتصال افزونهٔ NOVA ثبت شد؛ افزونه به‌صورت غیرفعال باقی می‌ماند."
        : "پروژه لینک شد و Adapter اولیه ساخته شد؛ اتصال اجرایی هنوز نیازمند پیاده‌سازی و آزمون است.");
    } catch (error) {
      setNotice(`اتصال پروژه ناموفق بود: ${String(error)}`);
    } finally {
      setBridgeBusy(false);
    }
  }

  async function unlinkBridgeItem(id: string) {
    if (!window.confirm("فقط اتصال و فایل‌های مدیریتی NOVA Bridge حذف می‌شوند. پوشه و فایل‌های پروژه اصلی دست‌نخورده باقی می‌مانند. ادامه می‌دهید؟")) return;
    setBridgeBusy(true);
    try {
      const response = await apiFetch(`/api/bridge/unlink/${encodeURIComponent(id)}`, { method: "POST" });
      if (!response.ok) throw new Error(await response.text());
      const result = await response.json();
      await Promise.all([loadBridgeStatus(), loadPlugins()]);
      setNotice(result.source_preserved ? "اتصال حذف شد؛ پروژه اصلی حفظ شده است." : "اتصال حذف شد.");
    } catch (error) {
      setNotice(`قطع اتصال ناموفق بود: ${String(error)}`);
    } finally {
      setBridgeBusy(false);
    }
  }

  async function saveBridgeController(id: string) {
    const selectedModel = bridgeControllerDrafts[id] || "";
    try {
      const response = await apiFetch(`/api/bridge/${encodeURIComponent(id)}/controller`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ controller_model: selectedModel || null }),
      });
      if (!response.ok) throw new Error(await response.text());
      const data = await response.json();
      setBridgeItems((old) => old.map((item) => item.id === id ? { ...item, ...data.link } : item));
      setNotice("مدل کنترل‌کننده برای این اتصال ذخیره شد. انتخاب مدل هنوز به‌معنای فعال شدن اجرای خودکار نیست.");
    } catch (error) {
      setNotice(`ذخیره مدل کنترل‌کننده ناموفق بود: ${String(error)}`);
    }
  }

  async function fetchWebLink() {
    if (!webUrl.trim() || webBusy) return;
    setWebBusy(true);
    setWebResult(null);
    setWebSummary("");
    try {
      const response = await apiFetch("/api/web/fetch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: webUrl.trim() }),
      });
      if (!response.ok) throw new Error(await response.text());
      const result = await response.json();
      setWebResult(result);
      setNotice("متن صفحه عمومی دریافت و استخراج شد.");
    } catch (error) {
      setNotice(`دریافت لینک ناموفق بود: ${String(error)}`);
    } finally {
      setWebBusy(false);
    }
  }

  async function summarizeWebLink() {
    if (!webResult || webBusy) return;
    setWebBusy(true);
    setWebSummary("");
    try {
      const response = await apiFetch("/api/web/summarize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: webResult.url, title: webResult.title, text: webResult.text.slice(0, 16000) }),
      });
      if (!response.ok) throw new Error(await response.text());
      const result = await response.json();
      setWebSummary(result.summary || "");
    } catch (error) {
      setNotice(`خلاصه‌سازی محلی ناموفق بود: ${String(error)}`);
    } finally {
      setWebBusy(false);
    }
  }

  async function enableNativeBridgePlugin(id: string) {
    const item = bridgeItems.find((entry) => entry.id === id);
    if (!item?.core_plugin_id) return;
    if (!window.confirm("این افزونه کد Python پروژه را با مجوزهای حساب ویندوز شما و خارج از sandbox سیستم‌عامل بارگذاری می‌کند. فقط کد منبع مورداعتماد را فعال کنید. ادامه؟")) return;
    setBridgeBusy(true);
    try {
      const response = await apiFetch(`/api/bridge/${encodeURIComponent(id)}/enable`, { method: "POST" });
      if (!response.ok) throw new Error(await response.text());
      await Promise.all([loadBridgeStatus(), loadPlugins()]);
      setNotice("افزونهٔ native فعال شد؛ فراخوانی ابزارها همچنان از کنترل دسترسی عبور می‌کند.");
    } catch (error) {
      setNotice(`فعال‌سازی افزونه ناموفق بود: ${String(error)}`);
    } finally {
      setBridgeBusy(false);
    }
  }

  async function disableNativeBridgePlugin(id: string) {
    setBridgeBusy(true);
    try {
      const response = await apiFetch(`/api/bridge/${encodeURIComponent(id)}/disable`, { method: "POST" });
      if (!response.ok) throw new Error(await response.text());
      setBridgePlans((old) => { const next = { ...old }; delete next[id]; return next; });
      await Promise.all([loadBridgeStatus(), loadPlugins()]);
      setNotice("افزونهٔ native غیرفعال شد.");
    } catch (error) {
      setNotice(`غیرفعال‌سازی افزونه ناموفق بود: ${String(error)}`);
    } finally {
      setBridgeBusy(false);
    }
  }

  async function planBridgeTask(id: string) {
    const request = (bridgeTaskRequests[id] || "").trim();
    if (!request || bridgeBusy) return;
    setBridgeBusy(true);
    setBridgePlans((old) => { const next = { ...old }; delete next[id]; return next; });
    setBridgeResults((old) => { const next = { ...old }; delete next[id]; return next; });
    try {
      const response = await apiFetch(`/api/bridge/${encodeURIComponent(id)}/plan`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ request }),
      });
      if (!response.ok) throw new Error(await response.text());
      const plan = await response.json();
      setBridgePlans((old) => ({ ...old, [id]: plan }));
    } catch (error) {
      setNotice(`ساخت برنامهٔ ابزار ناموفق بود: ${String(error)}`);
    } finally {
      setBridgeBusy(false);
    }
  }

  async function executeBridgePlan(id: string) {
    const plan = bridgePlans[id];
    if (!plan || busy || bridgeBusy) return;
    setBusy(true); // Reuse NOVA's live permission prompt while the tool executes.
    try {
      const response = await apiFetch("/api/bridge/execute", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ bridge_id: id, tool_id: plan.tool_id, arguments: plan.arguments }),
      });
      if (!response.ok) throw new Error(await response.text());
      const result = await response.json();
      setBridgeResults((old) => ({ ...old, [id]: result }));
      setNotice("ابزار اجرا شد و خروجی ساختاریافته دریافت شد.");
    } catch (error) {
      setNotice(`اجرای ابزار ناموفق بود یا مجوز رد شد: ${String(error)}`);
    } finally {
      setBusy(false);
    }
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
    if (!busy) {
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
  }, [busy]);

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
    } else if (page === "bridge") {
      void loadBridgeStatus();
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
    bridge: "NOVA Bridge",
    settings: "تنظیمات",
    logs: "گزارش‌ها",
  };

  return (
    <div className={`${dark ? "app dark" : "app light"} ${BRIDGE_MODE ? "bridge-shell" : ""}`} dir="rtl">
      {sidebar && (
        <aside className="sidebar">
          <div className="brand">
            <div className="brand-mark"><img src="./nova-mark.svg" alt="" /></div>
            <div><b>{BRIDGE_MODE ? "NOVA Bridge" : "NOVA"}</b><small>{BRIDGE_MODE ? "TOOL CONNECTIVITY" : "LOCAL INTELLIGENCE"}</small></div>
            <button className="icon-btn push" onClick={() => setSidebar(false)} title="بستن نوار کناری"><PanelLeftClose size={18} /></button>
          </div>
          {!BRIDGE_MODE && (
            <>
              <button className="new-chat" onClick={() => void createConversation()}><Plus size={17} /> گفتگوی جدید <span>Ctrl K</span></button>
              <div className="side-search"><Search size={15} /><input placeholder="جستجو در گفتگوها" value={search} onChange={(event) => setSearch(event.target.value)} /></div>
              <div className="side-label">فضای کاری</div>
              <button className={page === "chat" ? "nav active" : "nav"} onClick={() => setPage("chat")}><MessageSquare size={17} /> گفتگوها</button>
              <button className={page === "models" ? "nav active" : "nav"} onClick={() => setPage("models")}><Workflow size={17} /> مدیریت مدل‌ها</button>
              <button className={page === "memory" ? "nav active" : "nav"} onClick={() => setPage("memory")}><Archive size={17} /> حافظه NOVA</button>
              <button className={page === "plugins" ? "nav active" : "nav"} onClick={() => setPage("plugins")}><Zap size={17} /> افزونه‌ها</button>
              <button className={page === "settings" ? "nav active" : "nav"} onClick={() => setPage("settings")}><SlidersHorizontal size={17} /> تنظیمات</button>
              <button className={page === "logs" ? "nav active" : "nav"} onClick={() => setPage("logs")}><Activity size={17} /> گزارش خطاها</button>
              <div className="history-head"><span>گفتگوهای اخیر</span><MoreHorizontal size={16} /></div>
            </>
          )}
          <button className={page === "bridge" ? "nav active" : "nav"} onClick={() => setPage("bridge")}><Plug size={17} /> NOVA Bridge</button>
          {!BRIDGE_MODE && <div className="history-list">
            {filtered.map((conversation) => (
              <div key={conversation.id} className={`history-item ${currentId === conversation.id ? "selected" : ""}`}>
                <button onClick={() => { void openConversation(conversation.id); setPage("chat"); }}>
                  <MessageSquare size={15} /><span>{conversation.title}</span>
                </button>
                <button className="rename" onClick={() => void renameConversation(conversation.id)} title="تغییر نام گفتگو"><Pencil size={13} /></button>
                <button className="delete" onClick={() => void deleteConversation(conversation.id)} title="حذف گفتگو"><Trash2 size={14} /></button>
              </div>
            ))}
          </div>}
          {!BRIDGE_MODE && <div className="sidebar-foot">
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
          </div>}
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

            {page === "bridge" && (
              <>
                <div className="info-card bridge-hero">
                  <div className="bridge-heading">
                    <div>
                      <div className="eyebrow">NOVA EXTENSION LAYER</div>
                      <h2>اتصال ابزارها و پروژه‌ها</h2>
                      <p>یک پروژه محلی را بررسی کنید، نوع رابط و وابستگی‌های آن را ببینید و اتصال مدیریت‌شده بسازید.</p>
                    </div>
                    <div className="bridge-status"><i className={status.ollama_connected ? "online" : "offline"} />{status.ollama_connected ? "Ollama متصل" : "Ollama مستقل از اسکن"}</div>
                  </div>
                  <div className="bridge-actions">
                    <button className="bridge-primary" disabled={bridgeBusy} onClick={() => void analyzeLocalPlugin()}>
                      {bridgeBusy ? <RefreshCw size={16} className="spin" /> : <FolderOpen size={16} />}
                      Add Local Plugin — افزودن افزونه از پوشه
                    </button>
                    <button className="outline-btn" disabled={bridgeBusy} onClick={() => void loadBridgeStatus()}><RefreshCw size={15}/> تازه‌سازی اتصالات</button>
                  </div>
                  <small>بررسی فقط فایل‌ها و manifest را می‌خواند؛ هیچ اسکریپت، installer، container یا وابستگی ناشناسی اجرا نمی‌شود.</small>
                </div>

                {bridgeAnalysis && (
                  <div className="info-card bridge-analysis">
                    <div className="bridge-card-top">
                      <div><span className="bridge-kicker">STATIC ANALYSIS</span><h3>{bridgeAnalysis.name}</h3><small className="bridge-path">{bridgeAnalysis.path}</small></div>
                      <span className={`bridge-compat ${bridgeAnalysis.connection?.compatibility || ""}`}>{bridgeAnalysis.connection?.compatibility || "analysis_only"}</span>
                    </div>
                    <p>{bridgeAnalysis.description}</p>
                    <div className="bridge-tags">{(bridgeAnalysis.technologies || []).map((tech: string) => <span key={tech}>{tech}</span>)}</div>
                    <div className="bridge-facts">
                      <div><small>نوع اتصال پیشنهادی</small><b>{bridgeAnalysis.connection?.kind || "manual"}</b></div>
                      <div><small>نشانه‌های AI داخلی</small><b>{bridgeAnalysis.ai?.assessment === "likely_internal_ai" ? "احتمالاً پیدا شد" : "شناسایی نشد"}</b></div>
                      <div><small>فایل‌های بررسی‌شده</small><b>{bridgeAnalysis.scan?.files_examined ?? 0}</b></div>
                      <div><small>کد اجراشده</small><b>هیچ‌کدام</b></div>
                    </div>
                    <p className="route-reason">{bridgeAnalysis.connection?.reason}</p>
                    <div className="bridge-interfaces">
                      {bridgeAnalysis.interfaces?.rest_api && <span>REST API</span>}
                      {bridgeAnalysis.interfaces?.mcp && <span>MCP</span>}
                      {bridgeAnalysis.interfaces?.cli && <span>CLI</span>}
                      {bridgeAnalysis.interfaces?.docker && <span>Docker</span>}
                      {bridgeAnalysis.interfaces?.native_nova_plugin && <span>NOVA Manifest</span>}
                    </div>
                    {bridgeAnalysis.dependencies?.python?.length > 0 && <p className="bridge-deps"><b>Python:</b> {bridgeAnalysis.dependencies.python.join(", ")}</p>}
                    {bridgeAnalysis.dependencies?.node?.length > 0 && <p className="bridge-deps"><b>Node:</b> {bridgeAnalysis.dependencies.node.join(", ")}</p>}
                    {bridgeAnalysis.native_manifest_error && <p className="route-reason">خطای manifest: {bridgeAnalysis.native_manifest_error}</p>}
                    <div className="plugin-row">
                      <button className="bridge-primary" disabled={bridgeBusy} onClick={() => void confirmBridgeLink()}><Plug size={15}/> ساخت اتصال و Adapter</button>
                      <button className="outline-btn" disabled={bridgeBusy} onClick={() => setBridgeAnalysis(null)}>لغو</button>
                    </div>
                  </div>
                )}

                <div className="info-card bridge-web-card">
                  <div className="bridge-list-header">
                    <div><h3>NOVA Web — افزودن لینک</h3><small>دریافت صفحه عمومی و استخراج متن قابل‌خواندن</small></div>
                    <Globe2 size={18}/>
                  </div>
                  <div className="bridge-web-form">
                    <input type="url" className="bridge-search" value={webUrl} onChange={(event) => setWebUrl(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") void fetchWebLink(); }} placeholder="https://example.com/article" />
                    <button className="bridge-primary" disabled={webBusy || !webUrl.trim()} onClick={() => void fetchWebLink()}>
                      {webBusy ? <RefreshCw size={15} className="spin"/> : <Globe2 size={15}/>} دریافت صفحه
                    </button>
                  </div>
                  <small className="bridge-web-note">نسخهٔ فعلی لینک‌های عمومی HTTP/HTTPS را دریافت می‌کند؛ مقصدهای محلی/خصوصی مسدود هستند. جست‌وجوی چندمنبعی در این نسخه فعال نیست.</small>
                  {webResult && (
                    <div className="bridge-web-result">
                      <div className="bridge-web-title"><b>{webResult.title}</b><span>{webResult.characters} نویسه{webResult.truncated ? " · متن محدود شده" : ""}</span></div>
                      <code className="bridge-path">{webResult.url}</code>
                      <div className="bridge-web-controls">
                        <button className="outline-btn" disabled={webBusy} onClick={() => void summarizeWebLink()}><Sparkles size={14}/> خلاصه با Ollama محلی</button>
                        <button className="outline-btn" onClick={() => void navigator.clipboard.writeText(webResult.url)}><Copy size={14}/> کپی منبع</button>
                      </div>
                      {webSummary && <div className="bridge-web-summary"><b>خلاصهٔ NOVA</b><div className="markdown"><ReactMarkdown remarkPlugins={[remarkGfm]}>{webSummary}</ReactMarkdown></div></div>}
                      <details className="bridge-web-text">
                        <summary>نمایش متن استخراج‌شده</summary>
                        <pre>{webResult.text}</pre>
                      </details>
                    </div>
                  )}
                </div>

                <div className="info-card">
                  <div className="bridge-list-header">
                    <div><h3>اتصالات ثبت‌شده</h3><small>{bridgeItems.length} اتصال در NOVA Bridge</small></div>
                    <input className="bridge-search" placeholder="جست‌وجوی افزونه‌ها" value={bridgeSearch} onChange={(event) => setBridgeSearch(event.target.value)} />
                  </div>
                  {bridgeItems.filter((item) => (item.name + " " + item.id + " " + item.kind).toLowerCase().includes(bridgeSearch.toLowerCase())).map((item) => (
                    <article className="bridge-link-card" key={item.id}>
                      <div className="bridge-link-head">
                        <div className="bridge-link-icon"><Plug size={17}/></div>
                        <div className="bridge-link-title"><b>{item.name}</b><small>{item.id} · {item.kind} · v{item.version || "0.0.0"}</small></div>
                        <span className={item.native_manifest ? "bridge-state native" : "bridge-state manual"}>{item.status}</span>
                      </div>
                      <p className="bridge-path">{item.path}</p>
                      <p className="route-reason">{item.reason}</p>
                      {!item.path_exists && <p className="bridge-warning">پوشهٔ پروژه در مسیر قبلی پیدا نشد.</p>}
                      <div className="bridge-controller">
                        <label>مدل کنترل‌کننده</label>
                        <select className="model-role-select" value={bridgeControllerDrafts[item.id] || ""} onChange={(event) => setBridgeControllerDrafts((old) => ({ ...old, [item.id]: event.target.value }))}>
                          <option value="">بدون انتخاب مدل</option>
                          {bridgeModels.map((model) => <option key={model} value={model}>{model}</option>)}
                        </select>
                        <button className="outline-btn" onClick={() => void saveBridgeController(item.id)}>ذخیره مدل</button>
                      </div>
                      {item.native_manifest && (
                        <div className="bridge-native-controls">
                          <div className="bridge-native-enable">
                            {item.enabled
                              ? <button className="outline-btn danger-outline" disabled={bridgeBusy} onClick={() => void disableNativeBridgePlugin(item.id)}>غیرفعال‌سازی افزونه</button>
                              : <button className="outline-btn" disabled={bridgeBusy} onClick={() => void enableNativeBridgePlugin(item.id)}><ShieldCheck size={14}/> فعال‌سازی افزونهٔ مورداعتماد</button>}
                            <small>وضعیت Core: {item.core_status || "ثبت‌نشده"}</small>
                          </div>
                          <label className="bridge-task-label">درخواست برای AI Controller</label>
                          <textarea
                            className="bridge-task-input"
                            rows={2}
                            value={bridgeTaskRequests[item.id] || ""}
                            onChange={(event) => setBridgeTaskRequests((old) => ({ ...old, [item.id]: event.target.value }))}
                            placeholder="وظیفه‌ای را برای ابزارهای همین افزونه توضیح دهید..."
                            disabled={!item.enabled || !item.controller_model || bridgeBusy}
                          />
                          <button className="outline-btn" disabled={!item.enabled || !item.controller_model || !bridgeTaskRequests[item.id]?.trim() || bridgeBusy} onClick={() => void planBridgeTask(item.id)}>
                            <Sparkles size={14}/> ساخت برنامه با مدل کنترل‌کننده
                          </button>
                          {bridgePlans[item.id] && (
                            <div className="bridge-plan">
                              <div className="bridge-plan-title"><b>برنامهٔ پیشنهادی</b><span>{bridgePlans[item.id].model}</span></div>
                              <p>{bridgePlans[item.id].rationale}</p>
                              <div className="bridge-plan-tool">{bridgePlans[item.id].tool_id}</div>
                              <pre>{JSON.stringify(bridgePlans[item.id].arguments, null, 2)}</pre>
                              <button className="bridge-primary" disabled={busy || bridgeBusy} onClick={() => void executeBridgePlan(item.id)}>
                                <Zap size={14}/> اجرای ابزار با کنترل مجوز
                              </button>
                              <small className="bridge-web-note">هیچ ابزاری هنگام برنامه‌ریزی اجرا نمی‌شود. این دکمه اجرای واقعی را آغاز می‌کند؛ عملیات مجوزدار در پنجرهٔ تأیید NOVA متوقف می‌ماند.</small>
                            </div>
                          )}
                          {bridgeResults[item.id] && (
                            <div className="bridge-result">
                              <b>خروجی ابزار</b>
                              <pre>{JSON.stringify(bridgeResults[item.id].result, null, 2)}</pre>
                            </div>
                          )}
                        </div>
                      )}
                      <div className="bridge-link-footer">
                        <small>فایل‌های مدیریتی: {item.adapter_path ? "Adapter ایجاد شده" : "بدون Adapter"}</small>
                        <button className="outline-btn danger-outline" disabled={bridgeBusy} onClick={() => void unlinkBridgeItem(item.id)}><Unplug size={14}/> قطع اتصال</button>
                      </div>
                    </article>
                  ))}
                  {bridgeItems.length === 0 && <div className="bridge-empty"><FileSearch size={24}/><b>هنوز اتصالی ثبت نشده است</b><small>برای شروع یک پوشهٔ پروژه را انتخاب و بررسی کنید.</small></div>}
                </div>

                <div className="info-card bridge-security">
                  <div className="plugin-row"><ShieldCheck size={18}/><div><b>محدودیت‌های امنیتی نسخهٔ فعلی</b><small>پروژه‌های Python، Node، Docker، MCP و REST ابتدا فقط تحلیل می‌شوند. ساخت Adapter خودکار برای موارد بدون قرارداد معتبر، اسکلت اولیه تولید می‌کند و به‌معنای پشتیبانی اجرایی نیست. پروژهٔ اصلی هرگز با قطع اتصال حذف نمی‌شود.</small></div></div>
                </div>
              </>
            )}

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
