# Jan Architecture Analysis: Local Inference Engines (GGUF / MLX) and the Binary Extensibility Boundary

## 1. Architecture Overview

Jan is a Tauri desktop application (Rust backend + TypeScript/React frontend) that runs LLMs locally. Two local inference paths exist: **llama.cpp** for GGUF models and **MLX** for safetensors models on Apple Silicon. Both converge on the same pattern: spawn a child process that serves an OpenAI-compatible HTTP API on a random localhost port.

```
+--------------------------------------------------------------------+
|                          Jan Desktop App                            |
|                                                                     |
|  +----------------------------+   +------------------------------+  |
|  |     web-app (React UI)     |   |   @janhq/core abstractions   |  |
|  |                            |   |   AIEngine, EngineManager,   |  |
|  |  Chat UI, Model Manager,   |   |   BaseExtension, events      |  |
|  |  Settings, Downloads        |   +------------------------------+  |
|  +------------+---------------+                                     |
|               |  window.core.engineManager.get("mlx").chat(...)     |
|  +------------v-------------------------------------------------+   |
|  |                    Extension Layer (TypeScript)                |   |
|  |                                                               |   |
|  |  llamacpp-extension          mlx-extension                    |   |
|  |  provider = "llamacpp"       provider = "mlx"                 |   |
|  |  extends AIEngine            extends AIEngine                 |   |
|  |                                                               |   |
|  |  HTTP fetch to               HTTP fetch to                    |   |
|  |  localhost:{port}/v1/...     localhost:{port}/v1/...          |   |
|  +------+----------------------------+---------------------------+   |
|         |  invoke("plugin:llamacpp|  |  invoke("plugin:mlx|         |
|         |   load_llama_model")       |   load_mlx_model")           |
|  +------v----------------------------v---------------------------+   |
|  |                  Tauri Plugin Layer (Rust)                     |   |
|  |                                                               |   |
|  |  tauri-plugin-llamacpp       tauri-plugin-mlx                 |   |
|  |  State: HashMap<pid,         State: HashMap<pid,              |   |
|  |    LLamaBackendSession>        MlxBackendSession>             |   |
|  |  Spawns: llama-server        Spawns: mlx-server               |   |
|  +------+----------------------------+---------------------------+   |
|         |                            |                               |
|  +------v----------------------------v---------------------------+   |
|  |                Rust Proxy Server (localhost:1337)              |   |
|  |  /v1/chat/completions -> extract model -> find session        |   |
|  |  -> proxy to http://127.0.0.1:{session.port}/v1/...          |   |
|  +---------------------------------------------------------------+   |
+--------------------------------------------------------------------+
          |                            |
          v                            v
   +-------------+              +-------------+
   | llama-server |              | mlx-server  |
   | child process|              | child process|
   | C++ binary   |              | Swift binary |  <-- replaceable
   | port: N      |              | port: M      |
   +-------------+              +-------------+
    GGUF models                  safetensors models
```

**Data flow for a chat request:**
1. User types a message in the React UI
2. UI calls `EngineManager.instance().get("mlx").chat(request)`
3. The `mlx-extension` makes an HTTP POST to `http://localhost:{port}/v1/chat/completions`
4. The MLX server process handles inference and returns an SSE stream
5. The extension yields chunks back to the UI, which renders tokens incrementally

For external API consumers (e.g., other apps on the same machine), requests go through the proxy on `:1337`, which routes to the correct backend process based on the `model` field in the request body.

---

## 2. Extension System and AIEngine Abstraction

### 2.1 BaseExtension

All extensions inherit from `BaseExtension` (`core/src/browser/extension.ts`). It provides lifecycle hooks, settings management, and model registration:

```
BaseExtension
  ├── onLoad() / onUnload()         -- lifecycle
  ├── registerSettings() / getSetting() / updateSettings()  -- per-extension settings
  ├── registerModels()               -- register models with ModelManager
  ├── type() -> ExtensionTypeEnum    -- categorization (inference, assistant, etc.)
  └── install()                      -- extension installation
```

### 2.2 AIEngine

`AIEngine` (`core/src/browser/extensions/engines/AIEngine.ts:234`) extends `BaseExtension` and defines the abstract contract for all inference engines:

```typescript
abstract class AIEngine extends BaseExtension {
  abstract readonly provider: string    // Registry key: "llamacpp", "mlx", etc.

  override onLoad() {
    this.registerEngine()               // Auto-register on load
  }

  registerEngine() {
    EngineManager.instance().register(this)
  }
}
```

| Abstract Method | Signature | Purpose |
|---|---|---|
| `load` | `(modelId, settings?, isEmbedding?, bypassAutoUnload?) → SessionInfo` | Spawn inference server, return session with pid/port/api_key |
| `unload` | `(sessionId) → UnloadResult` | Terminate the server process |
| `chat` | `(opts, abortController?) → chatCompletion \| AsyncIterable<chatCompletionChunk>` | Send HTTP request to local server |
| `get` | `(modelId) → modelInfo \| undefined` | Read model.yml and return metadata |
| `list` | `() → modelInfo[]` | Scan models directory |
| `delete` | `(modelId) → void` | Remove model files |
| `update` | `(modelId, model) → void` | Rename/update model metadata |
| `import` | `(modelId, opts) → void` | Download or link model, create model.yml |
| `getLoadedModels` | `() → string[]` | Query Tauri plugin for running model IDs |
| `isToolSupported` | `(modelId) → boolean` | Check model metadata for tool calling support |

### 2.3 EngineManager

`EngineManager` (`core/src/browser/extensions/engines/EngineManager.ts`) is a singleton on `window.core.engineManager`. It's a simple `Map<string, AIEngine>`:

```typescript
class EngineManager {
  public engines = new Map<string, AIEngine>()

  register<T extends AIEngine>(engine: T) {
    this.engines.set(engine.provider, engine)     // key = "llamacpp" or "mlx"
  }

  get<T extends AIEngine>(provider: string): T | undefined {
    return this.engines.get(provider) as T | undefined
  }
}
```

At startup, `ExtensionProvider` (`web-app/src/providers/ExtensionProvider.tsx`) calls `ExtensionManager.registerActive()` → loads each extension module → calls `onLoad()` → each `AIEngine` subclass registers itself with `EngineManager`.

---

## 3. The Two Local Engines -- Side-by-Side

| Aspect | llama.cpp Engine | MLX Engine |
|---|---|---|
| **Provider ID** | `"llamacpp"` | `"mlx"` |
| **Extension** | `extensions/llamacpp-extension/src/index.ts` | `extensions/mlx-extension/src/index.ts` |
| **Model format** | GGUF (`.gguf`) | safetensors (`.safetensors` + `config.json` + tokenizer files) |
| **Platform** | Cross-platform (Windows, macOS, Linux) | macOS only (Apple Silicon M1+) |
| **Model directory** | `{janData}/llamacpp/models/{modelId}/` | `{janData}/mlx/models/{modelId}/` |
| **Model config** | `model.yml` | `model.yml` |
| **Tauri plugin** | `tauri-plugin-llamacpp` (Rust) | `tauri-plugin-mlx` (Rust) |
| **Binary spawned** | `llama-server` (downloaded per-backend) | `mlx-server` (bundled at `resources/bin/mlx-server`) |
| **Binary language** | C++ | Swift (mlx-swift + Hummingbird HTTP) |
| **Backend variants** | Many: CPU (AVX/AVX2/AVX512), CUDA, ROCm, Vulkan, Metal | Single binary |
| **API key env var** | `LLAMA_API_KEY` | `MLX_API_KEY` |
| **Vision support** | `mmproj.gguf` companion file | `config.json` architecture detection (VLM patterns) |
| **Tool support** | GGUF metadata `tokenizer.chat_template` | `tokenizer_config.json` / `chat_template.jinja` |

### model.yml structure (shared pattern)

```yaml
model_path: "mlx/models/qwen3-4B/model.safetensors"   # relative or absolute
name: "Qwen3 4B"
size_bytes: 4294967296
embedding: false
mmproj_path: "..."          # optional, for vision models
capabilities:               # optional
  - vision
  - tools
```

---

## 4. Process Management Pattern (Tauri Plugin Layer)

Both `tauri-plugin-llamacpp` and `tauri-plugin-mlx` follow an identical process management pattern. The MLX plugin is documented here as it is the focus of this analysis.

### 4.1 State Structure

`src-tauri/plugins/tauri-plugin-mlx/src/state.rs`:

```rust
pub struct MlxState {
    pub mlx_server_process: Arc<Mutex<HashMap<i32, MlxBackendSession>>>,
}

pub struct MlxBackendSession {
    pub child: tokio::process::Child,
    pub info: SessionInfo,
}

pub struct SessionInfo {
    pub pid: i32,
    pub port: i32,
    pub model_id: String,
    pub model_path: String,
    pub is_embedding: bool,
    pub api_key: String,
}
```

### 4.2 Load Model Flow

`src-tauri/plugins/tauri-plugin-mlx/src/commands.rs:52` -- `load_mlx_model`:

```
1. Resolve binary path: {resource_dir}/resources/bin/mlx-server
2. Validate binary exists on disk
3. Validate model path exists on disk
4. Extract API key from envs["MLX_API_KEY"]
5. Build CLI arguments:
   --model <path> --port <port> [--ctx-size <n>] [--api-key <key>]
   [--chat-template <t>] [--embedding] [--max-batch-size <n>]
   [--batch-timeout-ms <ms>] [--enable-continuous-batching]
   [--kv-block-size <n>] [--enable-prefix-caching]
6. Command::new(&bin_path).args(&args).envs(envs)
     .stdout(Stdio::piped()).stderr(Stdio::piped()).spawn()
7. Spawn tokio task to monitor stdout for ready signal
8. Spawn tokio task to monitor stderr for ready signal + capture errors
9. Loop: wait for ready_rx.recv() OR process exit OR timeout
10. On ready: store MlxBackendSession in HashMap keyed by PID
11. Return SessionInfo to frontend
```

### 4.3 Ready Signal Detection

`commands.rs:192-198` -- The plugin monitors stdout/stderr for these patterns (case-insensitive):

- `"http server listening"`
- `"server is listening"`
- `"server started"`
- `"ready to accept"`
- `"server started and listening on"`

The Swift server emits (`MLXServerCommand.swift:106-107`):
```swift
log("[mlx] http server listening on http://127.0.0.1:\(port)")
log("[mlx] server is listening on 127.0.0.1:\(port)")
```

### 4.4 Unload Flow

`commands.rs:332`, `process.rs:52`:

```
1. Remove session from HashMap by PID
2. Send SIGTERM to process
3. Wait up to 5 seconds for graceful exit
4. If still running after 5s, send SIGKILL
5. Return UnloadResult { success: true }
```

### 4.5 Other Plugin Commands

| Command | Purpose |
|---|---|
| `is_mlx_process_running` | Check if PID is alive via `sysinfo` |
| `get_mlx_random_port` | Find an unused TCP port avoiding active sessions |
| `find_mlx_session_by_model` | Look up session by model_id |
| `get_mlx_loaded_models` | Return all active model IDs |
| `get_mlx_all_sessions` | Return all SessionInfo objects |
| `cleanup_mlx_processes` | SIGTERM/SIGKILL all sessions (app exit) |

---

## 5. Request Routing (Proxy Server)

`src-tauri/src/core/server/proxy.rs` runs on `localhost:1337`.

For `POST /v1/chat/completions`, `/v1/completions`, `/v1/embeddings`:

```
1. Parse JSON body, extract "model" field
2. Lock provider_configs, search for a remote provider matching model_id
   (e.g., OpenAI, Anthropic, Mistral configured in settings)
3. If remote provider found:
   → proxy to {provider.base_url}/v1/{endpoint}
4. If no remote provider:
   a. Lock llama.cpp sessions HashMap
      → find session where info.model_id == model_id
   b. If not found, lock MLX sessions HashMap
      → find session where info.model_id == model_id
   c. proxy to http://127.0.0.1:{session.port}/v1{path}
      with Authorization: Bearer {session.api_key}
5. If no session found → HTTP 404 "No running session found"
```

The proxy is purely an HTTP forwarder. It does not know about GGUF, safetensors, Swift, or MLX. It only knows PIDs, ports, and model IDs.

---

## 6. The Binary Contract (Extensibility Boundary)

This is the critical architectural insight. The Tauri MLX plugin (`tauri-plugin-mlx`) is a **binary-agnostic process manager**. It has zero knowledge of MLX, Swift, or any ML framework. It:

- Spawns an executable at a known path
- Passes CLI arguments and environment variables
- Monitors stdout/stderr for a ready signal
- Stores the PID and port
- Proxies HTTP to `localhost:{port}`
- Sends SIGTERM/SIGKILL to terminate

**Any executable** placed at `{resource_dir}/resources/bin/mlx-server` that satisfies the following contract will work.

### 6.1 CLI Arguments

| Argument | Type | Required | Description |
|---|---|---|---|
| `--model <path>` | string | Yes | Absolute path to model directory or file |
| `--port <port>` | integer | Yes | TCP port to listen on |
| `--ctx-size <n>` | integer | No | Context window size (default: 4096) |
| `--api-key <key>` | string | No | Bearer token for authentication |
| `--chat-template <template>` | string | No | Custom chat template path |
| `--embedding` | flag | No | Run in embedding mode |
| `--max-batch-size <n>` | integer | No | Maximum batch size (0 = disabled) |
| `--batch-timeout-ms <ms>` | integer | No | Batch collection timeout |
| `--enable-continuous-batching` | flag | No | Enable continuous batching |
| `--kv-block-size <n>` | integer | No | KV cache block size |
| `--enable-prefix-caching` | flag | No | Enable prompt prefix caching |

### 6.2 Environment Variables

| Variable | Description |
|---|---|
| `MLX_API_KEY` | Same value as `--api-key` (provided redundantly via env) |

### 6.3 Ready Signal

Print to stdout **or** stderr a line containing one of (case-insensitive):

- `"http server listening"`
- `"server is listening"`
- `"server started"`
- `"ready to accept"`
- `"server started and listening on"`

**Timing:** Must print AFTER model is loaded and the HTTP server socket is bound. The Tauri plugin blocks the frontend `load()` call until this signal arrives or the timeout expires.

### 6.4 HTTP API Endpoints

All on `127.0.0.1:{port}`:

| Endpoint | Method | Required | Description |
|---|---|---|---|
| `/health` | GET | Yes | Returns `{"status": "ok"}` |
| `/v1/chat/completions` | POST | Yes | OpenAI-compatible chat (streaming + non-streaming) |
| `/v1/models` | GET | Recommended | List loaded models |
| `/v1/cancel` | POST | Optional | Cancel active generation |
| `/metrics` | GET | Optional | Performance metrics |

### 6.5 Authentication

If `--api-key` is provided and non-empty:
- Validate `Authorization: Bearer <key>` header on all `/v1/*` endpoints
- Return HTTP 401 on invalid/missing token

### 6.6 Streaming Format (SSE)

For `stream: true` requests, the response must use Server-Sent Events:

```
data: {"id":"chatcmpl-xxx","object":"chat.completion.chunk","created":1234567890,"model":"...","choices":[{"index":0,"delta":{"content":"Hello"},"finish_reason":null}]}

data: {"id":"chatcmpl-xxx","object":"chat.completion.chunk","created":1234567890,"model":"...","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}

data: [DONE]

```

The `mlx-extension` streaming parser (`index.ts:464-501`):
- Splits on `\n`
- Trims each line
- Skips empty lines and `data: [DONE]`
- Strips `data: ` prefix, parses JSON
- Checks for `error: ` prefix for error events

### 6.7 Process Lifecycle

- Handle `SIGTERM` gracefully (clean shutdown within 5 seconds)
- Exit with non-zero code on fatal errors
- Write error details to stderr (the Rust plugin captures stderr and parses it for error context via `MlxError::from_stderr`)

### 6.8 What the Binary Does NOT Need to Handle

| Concern | Handled by |
|---|---|
| Model discovery and listing | TypeScript extension (`mlx-extension`) |
| Model downloading / importing | TypeScript extension + download-extension |
| Session tracking (pid/port/model mapping) | Tauri plugin (`tauri-plugin-mlx`) |
| External request routing | Rust proxy (`proxy.rs`) |
| UI / settings | web-app (React) |
| Extension lifecycle | ExtensionManager |

---

## 7. Swapping Swift MLX Server with Python Implementation

### 7.1 Why It Works

The Tauri plugin calls `Command::new(&bin_path)` where `bin_path = {resource_dir}/resources/bin/mlx-server`. This can be **any executable** -- a Swift binary, a PyInstaller-bundled Python app, a shell script, a Go binary, etc. The plugin does not inspect the binary or care about its implementation language.

The TypeScript extension communicates purely over HTTP (`fetch()` to `localhost:{port}`). It does not use FFI, shared memory, or any language-specific mechanism.

### 7.2 What Changes

| Component | Needs change? | Reason |
|---|---|---|
| `mlx-server/` (Swift source) | **Replaced** | New Python implementation replaces the Swift server |
| Build system (Makefile, CI) | **Yes** | Must build/bundle Python binary instead of Swift binary |
| `src-tauri/resources/bin/mlx-server` | **Yes** | New binary placed here |
| `mlx-extension/src/index.ts` | **No** | Communicates via HTTP -- protocol unchanged |
| `tauri-plugin-mlx/` (Rust) | **No** | Binary-agnostic process manager |
| `proxy.rs` | **No** | HTTP proxy, protocol-level routing |
| `core/` (AIEngine, EngineManager) | **No** | Abstract interfaces, implementation-unaware |
| `web-app/` (React UI) | **No** | Interacts through extension layer |

### 7.3 Implementation Approach

**Option A: PyInstaller-bundled executable (recommended for distribution)**

```
python-mlx-server/
  ├── mlx_server_main.py          # Entry point
  ├── openai_types.py             # Request/response models
  ├── requirements.txt            # mlx-lm, fastapi, uvicorn
  └── build.sh                    # PyInstaller build script
```

Package as: `pyinstaller --onefile --name mlx-server mlx_server_main.py`
Place output at: `src-tauri/resources/bin/mlx-server`

**Option B: Shell script wrapper (development only)**

```bash
#!/bin/bash
exec python3 "$(dirname "$0")/mlx_server_main.py" "$@"
```

### 7.4 Python Server Implementation Outline

```python
# mlx_server_main.py

import argparse
import signal
import sys
import uvicorn
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--ctx-size", type=int, default=4096)
    parser.add_argument("--api-key", default="")
    parser.add_argument("--chat-template", default="")
    parser.add_argument("--embedding", action="store_true")
    parser.add_argument("--max-batch-size", type=int, default=0)
    parser.add_argument("--batch-timeout-ms", type=int, default=0)
    parser.add_argument("--enable-continuous-batching", action="store_true")
    parser.add_argument("--kv-block-size", type=int, default=0)
    parser.add_argument("--enable-prefix-caching", action="store_true")
    args = parser.parse_args()

    # --- Load model using mlx-lm ---
    import mlx_lm
    model, tokenizer = mlx_lm.load(args.model)

    # --- Build FastAPI app ---
    app = FastAPI()

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/v1/models")
    async def list_models():
        # Return loaded model info
        ...

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        # Validate Bearer token
        # Parse OpenAI ChatCompletionRequest
        # If stream=true: return StreamingResponse with SSE
        # If stream=false: return JSON ChatCompletion
        ...

    # --- SIGTERM handler ---
    def handle_sigterm(signum, frame):
        sys.exit(0)
    signal.signal(signal.SIGTERM, handle_sigterm)

    # --- Print ready signal (MUST be after model load, before server.run) ---
    # Use stderr with flush to avoid Python stdout buffering issues
    print(f"server is listening on 127.0.0.1:{args.port}", file=sys.stderr, flush=True)

    # --- Run server ---
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
```

### 7.5 Critical Implementation Details

**Stdout/stderr buffering:**
Python buffers stdout by default. The ready signal MUST be delivered immediately to the Tauri plugin, which is monitoring the output byte-by-byte. Solutions:
- `print(..., flush=True)`
- `sys.stderr.write(msg + "\n"); sys.stderr.flush()`
- Set `PYTHONUNBUFFERED=1` environment variable
- Use `-u` flag: `python3 -u mlx_server_main.py`

**Ready signal timing:**
The Tauri plugin blocks the frontend `load()` call until the ready signal arrives. If you print it before the model is loaded or the socket is bound, subsequent HTTP requests will fail. If you print it too late (after `uvicorn.run()`), it will never arrive because `run()` blocks. The signal must be emitted in a uvicorn startup event or just before `uvicorn.run()` if the socket binding is synchronous.

A reliable approach with uvicorn:
```python
@app.on_event("startup")
async def on_startup():
    print(f"server is listening on 127.0.0.1:{port}", file=sys.stderr, flush=True)
```

**Port binding:**
Must bind to `127.0.0.1`, not `0.0.0.0`. The extension and proxy hardcode `http://localhost:{port}` URLs.

**SSE streaming format:**
Must exactly match: `data: {json}\n\n` (two newlines). The extension parser (`mlx-extension/src/index.ts:474-501`) splits on `\n`, trims, and checks for `data: ` prefix. The `[DONE]` sentinel must be `data: [DONE]\n\n`.

**Error messages on stderr:**
The Rust plugin parses stderr via `MlxError::from_stderr` for patterns like `"out of memory"`, `"failed to allocate"`, `"insufficient memory"` to produce specific user-facing error codes. The Python server should emit similar messages on OOM.

**Model path:**
The `--model` argument receives an absolute path to either:
- A model directory containing `model.safetensors`, `config.json`, `tokenizer.json`, etc. (typical for MLX models)
- A specific file path

For `mlx-lm`, the directory path is what you pass to `mlx_lm.load()`.

---

## 8. Risks and Considerations

### 8.1 Binary Size

| Approach | Approximate Size |
|---|---|
| Swift binary (current) | ~15-30 MB + Metal shader bundle |
| PyInstaller (--onefile) | 150-400 MB (includes Python runtime + mlx + numpy) |
| Nuitka | 80-200 MB |
| System Python + script | ~1 KB (requires Python + pip install) |

### 8.2 Startup Time

Python adds ~1-2 seconds for interpreter initialization beyond Swift. Model loading time (typically 5-30 seconds depending on model size) dominates, so this is usually acceptable.

### 8.3 Memory Overhead

Python's runtime adds ~50-100 MB of resident memory beyond what the model itself requires. On machines with 16+ GB, this is negligible.

### 8.4 Feature Parity Checklist

| Feature | Swift server | Python server (must have) |
|---|---|---|
| `/v1/chat/completions` (non-streaming) | Yes | **Yes** |
| `/v1/chat/completions` (SSE streaming) | Yes | **Yes** |
| `/v1/models` | Yes | **Yes** |
| `/health` | Yes | **Yes** |
| Bearer token auth | Yes | **Yes** |
| Tool calling (function calling) | Yes | **Yes** (if model supports it) |
| Vision (VLM) | Yes | Depends on `mlx-lm` VLM support |
| Prompt caching (KV cache reuse) | Yes | Optional (nice-to-have) |
| Batch processing | Yes | Optional |
| `/v1/cancel` | Yes | Recommended |
| `/metrics` | Yes | Optional |
| SIGTERM graceful shutdown | Yes | **Yes** |

### 8.5 Existing Test Assets

The `mlx-server/scripts/` directory contains:
- `benchmark.py` -- Performance benchmarking against the server's API
- `simple_bench.py` -- Simple request/response validation

These scripts target the OpenAI-compatible HTTP API and can be used to validate a Python replacement produces correct responses and streaming behavior.
