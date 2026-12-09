"""Background worker: sends queued invoices to FBR and runs the WhatsApp agent.

Run:  python -m app.worker
Several can run at once; jobs are leased with SKIP LOCKED, so none is sent twice in
parallel. Stop with Ctrl+C or SIGTERM; it finishes the current job first.
"""

import logging
import signal
import time
from types import FrameType

from app.ai import agent
from app.core.config import get_settings
from app.services.fbr.submit import run_once

log = logging.getLogger("worker")
_stop = False


def _handle(signum: int, _: FrameType | None) -> None:
    global _stop
    _stop = True
    log.info("signal %s received, stopping after current batch", signum)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)
    interval = get_settings().fbr_worker_interval_seconds
    log.info("FBR worker started (base %s, every %.1fs)", get_settings().fbr_api_base, interval)
    while not _stop:
        try:
            n = run_once()
            if n:
                log.info("processed %d FBR submission(s)", n)
            m = agent.run_once()
            if m:
                log.info("agent handled %d WhatsApp message(s)", m)
        except Exception:
            log.exception("worker cycle failed; will try again")
        for _ in range(int(interval * 10)):
            if _stop:
                break
            time.sleep(0.1)


if __name__ == "__main__":
    main()
