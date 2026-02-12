import argparse
import sys


def main():
    sys.stdout.reconfigure(line_buffering=True)

    parser = argparse.ArgumentParser(description="Python MLX backend for Jan")
    parser.add_argument("--model", required=True, help="Path to the MLX model directory")
    parser.add_argument("--port", type=int, default=8000, help="Server port")
    parser.add_argument("--ctx-size", type=int, default=0, help="Context size (0 = model default)")
    parser.add_argument("--api-key", default="", help="Bearer token for API authentication")
    parser.add_argument("--chat-template", default="", help="Chat template string")
    parser.add_argument("--embedding", action="store_true", help="Run as embedding model")
    parser.add_argument("--max-batch-size", type=int, default=0, help="Max concurrent requests")
    parser.add_argument("--batch-timeout-ms", type=int, default=0, help="Batch timeout (ignored)")
    parser.add_argument("--enable-continuous-batching", action="store_true", help="(ignored)")
    parser.add_argument("--kv-block-size", type=int, default=0, help="(ignored)")
    parser.add_argument("--enable-prefix-caching", action="store_true", help="Enable prompt caching")

    args = parser.parse_args()

    from mlx_py_server.server import run_server

    run_server(args)


if __name__ == "__main__":
    main()
