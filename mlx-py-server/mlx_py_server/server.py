import asyncio
import json
import logging
import os
import tempfile

logger = logging.getLogger("mlx_py_server")

# VLM architecture patterns (lowercase)
_VLM_PATTERNS = [
    "vl", "vlm", "vision", "llava", "qwen2vl", "qwen3vl",
    "idefics", "fuyu", "paligemma", "clip", "siglip",
]


def detect_model_type(model_path: str, is_embedding: bool) -> str:
    if is_embedding:
        return "embeddings"

    config_path = os.path.join(model_path, "config.json")
    if not os.path.isfile(config_path):
        # model_path might point to a file (e.g. model.safetensors); try parent dir
        parent = os.path.dirname(model_path)
        config_path = os.path.join(parent, "config.json")
        if not os.path.isfile(config_path):
            return "lm"

    try:
        with open(config_path) as f:
            config = json.load(f)
    except (json.JSONDecodeError, OSError):
        return "lm"

    architectures = config.get("architectures", [])
    if architectures:
        arch_lower = architectures[0].lower()
        if any(p in arch_lower for p in _VLM_PATTERNS):
            return "multimodal"

    if config.get("visual_architectures") or config.get("vision_config"):
        return "multimodal"

    return "lm"


def build_config(args):
    from app.config import MLXServerConfig

    # Resolve model directory: if --model points to a file, use its parent
    model_path = args.model
    if os.path.isfile(model_path):
        model_dir = os.path.dirname(model_path)
    else:
        model_dir = model_path

    model_type = detect_model_type(model_dir, args.embedding)

    chat_template_file = None
    if args.chat_template:
        tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".jinja", delete=False)
        tmp.write(args.chat_template)
        tmp.close()
        chat_template_file = tmp.name

    context_length = args.ctx_size if args.ctx_size > 0 else None
    max_concurrency = args.max_batch_size if args.max_batch_size > 0 else 1
    prompt_cache_size = 10 if args.enable_prefix_caching else 0

    return MLXServerConfig(
        model_path=model_dir,
        model_type=model_type,
        port=args.port,
        host="127.0.0.1",
        context_length=context_length,
        max_concurrency=max_concurrency,
        chat_template_file=chat_template_file,
        no_log_file=True,
        prompt_cache_size=prompt_cache_size,
    )


def run_server(args):
    from app.server import setup_server
    import app.server as server_module

    from mlx_py_server.auth import BearerAuthMiddleware
    from mlx_py_server.signals import ReadySignalServer, setup_signal_handlers

    setup_signal_handlers()

    config = build_config(args)
    uv_config = setup_server(config)

    # The FastAPI app is now set as the module-level global by setup_server
    app = server_module.app

    # Add Bearer auth middleware if an API key was provided
    if args.api_key:
        app.add_middleware(BearerAuthMiddleware, api_key=args.api_key)

    # Use our custom server that prints the ready signal after startup
    server = ReadySignalServer(uv_config, port=args.port)
    asyncio.run(server.serve())
