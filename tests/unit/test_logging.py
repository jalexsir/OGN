import io
import logging

from ogn.logging_setup import setup_logging


def test_token_never_reaches_the_log():
    token = "123456:" + "z" * 35
    out = io.StringIO()
    setup_logging(token, out)
    logging.getLogger("httpx").info("POST https://api.telegram.org/bot%s/getMe", token)
    logging.getLogger("ogn").warning("адреса bot%s", token)
    try:
        raise RuntimeError(f"збій {token}")
    except RuntimeError:
        logging.getLogger("ogn").exception("помилка")
    text = out.getvalue()
    assert token not in text
    assert "getMe" not in text
    assert "bot***" in text and "збій ***" in text
