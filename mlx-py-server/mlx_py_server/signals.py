import logging
import signal
import sys

import uvicorn

logger = logging.getLogger("mlx_py_server")


class ReadySignalServer(uvicorn.Server):
    """Uvicorn server that prints a ready signal after startup completes.

    FastAPI ignores @app.on_event("startup") when a lifespan is set,
    and mlx-openai-server uses a lifespan. So we print the signal here,
    after uvicorn has bound the socket and finished the lifespan startup.
    """

    def __init__(self, config: uvicorn.Config, port: int):
        super().__init__(config)
        self._ready_port = port

    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            # These lines match the ready-signal patterns in commands.rs:193-198
            print(f"[mlx-py] http server listening on http://127.0.0.1:{self._ready_port}")
            print(f"[mlx-py] server is listening on 127.0.0.1:{self._ready_port}")
            sys.stdout.flush()


def setup_signal_handlers():
    def _handle_sigterm(signum, frame):
        logger.info("Received SIGTERM, shutting down")
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _handle_sigterm)
