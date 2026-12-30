from __future__ import annotations

import logging
import os

from waitress import serve

from bidengine.app import create_app


def main():
    logging.basicConfig(level=logging.INFO)
    app = create_app(start_worker=True)
    host = os.environ.get("BIDDOC_HOST", "127.0.0.1")
    port = int(os.environ.get("BIDDOC_PORT", "8791"))
    serve(app, host=host, port=port, threads=8, cleanup_interval=10)


if __name__ == "__main__":
    main()
