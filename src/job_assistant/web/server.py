"""Point d'entrée du serveur web local."""

import argparse
import logging
import os

import uvicorn

from job_assistant.web.app import create_app
from job_assistant.web.pdf_preview import PrivatePreviewAccessFilter


def main() -> None:
    parser = argparse.ArgumentParser(description="Interface web locale Job Assistant")
    parser.add_argument("--host", default=os.getenv("WEB_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("WEB_PORT", "8000")))
    args = parser.parse_args()
    logging.getLogger("uvicorn.access").addFilter(PrivatePreviewAccessFilter())
    uvicorn.run(create_app(), host=args.host, port=args.port, proxy_headers=False)


if __name__ == "__main__":
    main()
