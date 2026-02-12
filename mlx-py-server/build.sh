#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BUILD_DIR="$SCRIPT_DIR/build"
DIST_DIR="$SCRIPT_DIR/dist"
VENV_DIR="$BUILD_DIR/venv"

rm -rf "$BUILD_DIR" "$DIST_DIR" 2>/dev/null || python3 -c "
import shutil, os
for p in ['$BUILD_DIR', '$DIST_DIR']:
    if os.path.exists(p):
        os.system(f'chmod -R u+rwx \"{p}\" 2>/dev/null')
        shutil.rmtree(p, ignore_errors=True)
"

# Use uv if available (faster, avoids ensurepip issues), fall back to python3 -m venv
if command -v uv &>/dev/null; then
    uv venv "$VENV_DIR"
    source "$VENV_DIR/bin/activate"
    uv pip install --upgrade pip
    uv pip install 'pyinstaller==6.11.1'
    uv pip install -e "$SCRIPT_DIR"
else
    python3 -m venv "$VENV_DIR"
    source "$VENV_DIR/bin/activate"
    pip install --upgrade pip
    pip install 'pyinstaller==6.11.1'
    pip install -e "$SCRIPT_DIR"
fi

# ---------------------------------------------------------------------------
# Patch installed packages to make optional deps truly optional.
# This avoids bundling scipy/sklearn (saves ~200MB) and embedding/whisper deps.
# ---------------------------------------------------------------------------
SITE_PKGS="$VENV_DIR/lib/python3.*/site-packages"

echo "Patching app/handler/__init__.py (make embeddings optional)..."
HANDLER_INIT=$(echo $SITE_PKGS/app/handler/__init__.py)
cat > "$HANDLER_INIT" << 'PYEOF'
"""MLX model handlers for text and multimodal models."""
from .mlx_lm import MLXLMHandler
from .mlx_vlm import MLXVLMHandler

# Optional imports - only available if extras are installed
try:
    from .mlx_embeddings import MLXEmbeddingsHandler
except ImportError:
    MLXEmbeddingsHandler = None

try:
    from .mflux import MLXFluxHandler
    MFLUX_AVAILABLE = True
except ImportError:
    MLXFluxHandler = None
    MFLUX_AVAILABLE = False

__all__ = ["MLXLMHandler", "MLXVLMHandler", "MLXFluxHandler",
           "MLXEmbeddingsHandler", "MFLUX_AVAILABLE"]
PYEOF

echo "Patching app/server.py (make embeddings/whisper optional)..."
SERVER_PY=$(echo $SITE_PKGS/app/server.py)
python3 -c "
import re
with open('$SERVER_PY') as f:
    src = f.read()

# Make MLXEmbeddingsHandler import optional
src = src.replace(
    'from .handler.mlx_embeddings import MLXEmbeddingsHandler',
    '''try:
    from .handler.mlx_embeddings import MLXEmbeddingsHandler
except ImportError:
    MLXEmbeddingsHandler = None'''
)

# Make MLXWhisperHandler import optional
src = src.replace(
    'from .handler.mlx_whisper import MLXWhisperHandler',
    '''try:
    from .handler.mlx_whisper import MLXWhisperHandler
except ImportError:
    MLXWhisperHandler = None'''
)

with open('$SERVER_PY', 'w') as f:
    f.write(src)
"

echo "Patching transformers candidate_generator.py (lazy sklearn import)..."
CANDIDATE_GEN=$(echo $SITE_PKGS/transformers/generation/candidate_generator.py)
if [ -f "$CANDIDATE_GEN" ]; then
    python3 << PYEOF
with open('$CANDIDATE_GEN') as f:
    src = f.read()
# Replace the guarded sklearn import with a try/except
old = '''if is_sklearn_available():
    from sklearn.metrics import roc_curve'''
new = '''if is_sklearn_available():
    try:
        from sklearn.metrics import roc_curve
    except ImportError:
        roc_curve = None'''
src = src.replace(old, new)
with open('$CANDIDATE_GEN', 'w') as f:
    f.write(src)
PYEOF
fi

echo "Patches applied. Running PyInstaller..."

pyinstaller "$SCRIPT_DIR/mlx-py-server.spec" \
    --distpath "$DIST_DIR" \
    --workpath "$BUILD_DIR/pyinstaller" \
    --noconfirm

deactivate
echo "Binary: $DIST_DIR/mlx-py-server/mlx-py-server"
