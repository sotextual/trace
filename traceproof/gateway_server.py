"""Run the private gateway in a single Uvicorn process with a persistent ledger."""
import os
from pathlib import Path
import logging
import fcntl

from .gateway import Credentials, Gateway, GatewayASGI, GatewayLedger
from .provider_http import HTTPProvider


def main():
    import uvicorn
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO)
    path = Path(os.environ["TRACE_GATEWAY_DB"]).resolve()
    token = Path(os.environ["TRACE_PROVIDER_TOKEN_FILE"]).read_text(encoding="ascii").strip()
    credentials = Credentials.from_file(os.environ["TRACE_CREDENTIALS_FILE"])
    provider = HTTPProvider(os.environ["TRACE_PROVIDER_URL"], token)
    # The SQLite deployment is intentionally single process, including across restarts.
    # Advisory locks require a local filesystem and all instances to use this entry point.
    with path.with_suffix(path.suffix + ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another gateway process owns this ledger") from None
        app = GatewayASGI(Gateway(GatewayLedger(path), credentials, provider))
        uvicorn.run(app, host=os.environ.get("TRACE_HOST", "127.0.0.1"),
                    port=int(os.environ.get("PORT", "8080")), workers=1,
                    limit_concurrency=32, timeout_keep_alive=5,
                    timeout_graceful_shutdown=30, proxy_headers=False,
                    access_log=False, server_header=False, ws="none")


if __name__ == "__main__":
    main()
