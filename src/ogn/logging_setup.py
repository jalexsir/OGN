"""Журнал роботи без секретів (FR-026)."""

import logging
import sys


class RedactingFormatter(logging.Formatter):
    """Вилучає секрет з готового рядка, зокрема з тексту винятків."""

    def __init__(self, secret: str) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self._secret = secret

    def format(self, record: logging.LogRecord) -> str:
        return super().format(record).replace(self._secret, "***")


def setup_logging(secret: str, stream=None) -> None:
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(RedactingFormatter(secret))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # httpx на рівні INFO записує адреси запитів, а в адресах Telegram є токен.
    for name in ("httpx", "httpcore", "apscheduler", "trafilatura"):
        logging.getLogger(name).setLevel(logging.WARNING)
