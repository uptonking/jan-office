# Python MLX Backend for Jan

Jan ships with a built-in Swift MLX server (`mlx-server`) for running models on Apple Silicon. The Python MLX backend is an alternative that uses [mlx-openai-server](https://github.com/cubist38/mlx-openai-server) under the hood, giving you access to the latest MLX ecosystem improvements (new model architectures, tool calling parsers, speculative decoding, etc.) without waiting for a Jan release.

The Python backend is packaged as a standalone binary via PyInstaller at `resources/bin/mlx-py-server/mlx-py-server`. Toggling between Swift and Python backends is a simple binary path switch -- no Python environment configuration needed.

> **Note:** You don't need to install Python dependencies manually. All dependencies (`mlx`, `mlx-lm`, `transformers`, `torch`, etc.) are bundled into the binary at build time. The `make build-mlx-py-server` command handles this automatically in a temporary virtual environment.

## Prerequisites

- macOS with Apple Silicon (M1/M2/M3/M4)
- Jan built from source (see [Build from Source](README.md#build-from-source) in the README)

## Setup

1. Build the Python MLX backend binary:

```bash
make build-mlx-py-server
```

2. Open Jan
3. Go to **Settings > MLX Engine**
4. Enable **Use Python MLX Backend**
5. Load any MLX model and chat

That's it -- no venv, no pip install, no Python path configuration.

## Building the binary

The build script creates a temporary venv, installs all dependencies, and uses PyInstaller to produce a standalone binary:

```bash
cd mlx-py-server && ./build.sh
```

Output is at `mlx-py-server/dist/mlx-py-server/mlx-py-server`. The `make build-mlx-py-server` target copies this into `src-tauri/resources/bin/mlx-py-server/` and handles code signing.

## Standalone testing (without Jan)

You can test the packaged binary directly:

```bash
# Check it runs
./mlx-py-server/dist/mlx-py-server/mlx-py-server --help

# Start the server
./mlx-py-server/dist/mlx-py-server/mlx-py-server \
  --model /path/to/mlx-safetensors-model \
  --port 9999 \
  --api-key testkey

# In another terminal:
# Health check
curl http://127.0.0.1:9999/health

# List models
curl -H "Authorization: Bearer testkey" http://127.0.0.1:9999/v1/models

# Chat completion (streaming)
curl -H "Authorization: Bearer testkey" \
     -H "Content-Type: application/json" \
     -d '{"model":"test","messages":[{"role":"user","content":"hello"}],"stream":true}' \
     http://127.0.0.1:9999/v1/chat/completions
```

Stop the server with Ctrl+C or `kill <pid>`.

## CLI arguments

The binary accepts the same arguments as the Swift `mlx-server` binary so Jan's Rust plugin can spawn either backend identically.

| Argument | Description |
|---|---|
| `--model <path>` | Path to the MLX safetensors model directory (required) |
| `--port <n>` | Server port (default: 8000) |
| `--ctx-size <n>` | Context length; 0 = model default |
| `--api-key <key>` | Bearer token for API auth; empty = no auth |
| `--chat-template <str>` | Chat template string (written to temp file) |
| `--embedding` | Run as embedding model |
| `--max-batch-size <n>` | Max concurrent requests (maps to `max_concurrency`) |
| `--enable-prefix-caching` | Enable prompt KV cache |
| `--batch-timeout-ms` | Accepted but ignored |
| `--enable-continuous-batching` | Accepted but ignored |
| `--kv-block-size` | Accepted but ignored |

## Switching back to Swift

Disable the **Use Python MLX Backend** checkbox in Jan settings. The next model load will use the built-in Swift server. No restart required -- the setting takes effect per model load.

## Development

For development on the Python wrapper itself, you can still use a local venv:

```bash
python3 -m venv ~/mlx-venv
source ~/mlx-venv/bin/activate
pip install -e mlx-py-server
python -m mlx_py_server --model /path/to/model --port 9999 --api-key test
```

After making changes, rebuild the binary with `make build-mlx-py-server`.

## Troubleshooting

**"MLX server binary not found"**
The PyInstaller binary hasn't been built yet. Run `make build-mlx-py-server` from the Jan repo root.

**Model load times out**
The Python backend loads the model during startup (via `mlx-openai-server`'s lifespan). Large models may take longer than the default 600s timeout. The server prints the ready signal only after the model is fully loaded. Check Jan's logs for `[mlx stdout]` lines to see progress.

**Missing module errors at runtime**
PyInstaller may miss dynamically imported modules. Add them to `hidden_imports` in `mlx-py-server/mlx-py-server.spec` and rebuild.

## Architecture

```
Jan UI
  |
  v
mlx-extension (TypeScript)
  |  sets ENABLE_MLX_PY_BACKEND in envs
  v
tauri-plugin-mlx (Rust)
  |  resolves binary path (mlx-server or mlx-py-server/mlx-py-server)
  |  validates binary exists, spawns process with CLI args
  |  monitors stdout for ready signal, manages PID
  v
mlx-py-server binary (PyInstaller-packaged)
  |  thin wrapper: argparse CLI, auth middleware, ready signal
  v
mlx-openai-server (bundled)
  |  FastAPI + uvicorn, MLX model handlers, OpenAI-compatible API
  v
MLX framework (Metal GPU)
```
