# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules, collect_data_files, collect_all

hidden_imports = []
for pkg in [
    'uvicorn', 'fastapi', 'starlette', 'pydantic', 'pydantic_core',
    'mlx', 'mlx_lm', 'mlx_vlm',
    'app',  # mlx-openai-server's internal package
    'tokenizers', 'safetensors', 'huggingface_hub',
    'mlx_py_server', 'outlines', 'outlines_core',
    'torch', 'interegular', 'numpy',
]:
    hidden_imports += collect_submodules(pkg)

hidden_imports += [
    'uvicorn.logging', 'uvicorn.loops', 'uvicorn.loops.auto',
    'uvicorn.protocols', 'uvicorn.protocols.http', 'uvicorn.protocols.http.auto',
    'uvicorn.protocols.websockets', 'uvicorn.protocols.websockets.auto',
    'uvicorn.lifespan', 'uvicorn.lifespan.on', 'uvicorn.lifespan.off',
    'anyio._backends._asyncio', 'multipart',
]

# transformers needs collect_all because it scans its own directory at runtime
tf_datas, tf_binaries, tf_hiddenimports = collect_all('transformers')
hidden_imports += tf_hiddenimports

datas = tf_datas
for pkg in ['mlx', 'mlx_lm', 'mlx_vlm', 'app', 'starlette', 'fastapi', 'outlines', 'airportsdata']:
    datas += collect_data_files(pkg)

a = Analysis(
    ['mlx_py_server/__main__.py'],
    datas=datas,
    binaries=tf_binaries,
    hiddenimports=hidden_imports,
    excludes=['torchvision', 'torchaudio', 'tensorflow', 'jax',
              'matplotlib', 'scipy', 'sklearn', 'pandas',
              'mlx_embeddings', 'mlx_whisper', 'mflux',
              'IPython', 'jupyter', 'notebook', 'pytest', 'setuptools', 'pip'],
    noarchive=True,
)
pyz = PYZ(a.pure, a.zipped_data)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True,
          name='mlx-py-server', strip=True, upx=False, console=True,
          target_arch='arm64')
coll = COLLECT(exe, a.binaries, a.datas, strip=True, upx=False,
               name='mlx-py-server')
