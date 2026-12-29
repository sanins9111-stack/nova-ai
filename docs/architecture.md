# NOVA AI architecture

```text
React + TypeScript UI
        | local HTTP + SSE
     FastAPI (127.0.0.1)
        |
  Conversation Store (SQLite)
        |
      Router
   /     |      \
Planner Coder  Tool Registry
  |       |         |
Ollama   Ollama  Plugin Manager
        |
     ModelManager (exclusive role switching)
```

## Runtime boundaries
- `core/` owns routing, planning, inference, model lifecycle, plugin loading, permissions and persistence.
- `api.py` is a local transport adapter. It does not replace the core.
- `frontend/` is a client of the local API; it contains no mock assistant responses.
- `storage/nova.sqlite3` persists conversation metadata and messages.

## Streaming
Ollama's `/api/chat` NDJSON stream is consumed incrementally by `OllamaClient.chat_stream`. FastAPI forwards each content chunk as Server-Sent Events. The automatic route still performs one non-streaming Planner classification call before the selected model begins token streaming. Manual Planner and Executor modes stream directly. Cancellation sets a request event and stops consuming the local stream; transport-level hard interruption depends on the active urllib/Ollama connection.

## Context budget
The API keeps a bounded tail of prior messages. `context_messages` caps message count and a conservative character budget derived from `ollama_options.num_ctx` caps approximate prompt size. This is a practical approximation, not an exact tokenizer. The Router receives prior turns with explicit role labels.

## Model lifecycle
`configs/models.yaml` is the source of exact model tags. `ModelManager` serializes calls and unloads the active model before switching. Automatic classification is performed by the planner model; coding route then streams through the executor model. Manual model selection is available in the UI. No claim is made that a configured model is installed until `/api/tags` confirms it.

## Plugin trust
Manifest and default-deny permission checks are retained. Plugins are Python modules imported in-process, not sandboxed. Filesystem, process, network and desktop operations must remain denied unless the user deliberately grants policy and a plugin explicitly declares the permission. A separate OS process sandbox is future work.
