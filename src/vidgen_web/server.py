"""`vidgen-web`: run the web app with uvicorn."""

from __future__ import annotations

import argparse


def main() -> None:
    import uvicorn

    from vidgen.config import Settings
    from vidgen.logs import configure_logging

    from .host import create_app

    parser = argparse.ArgumentParser(description="Run the vidgen web app")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    settings = Settings()
    configure_logging(settings)
    # log_config=None: uvicorn's own loggers go through ours (timestamps, log file)
    uvicorn.run(create_app(settings), host=args.host, port=args.port, log_config=None, access_log=False)


if __name__ == "__main__":  # pragma: no cover
    main()
