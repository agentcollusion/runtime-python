"""Optional, explicitly scoped usage reports. RuntimeClient never calls this module."""
from contextlib import contextmanager
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import secrets
import stat
from threading import Thread
import time
from typing import Iterator


def _visitor(home: Path) -> str | None:
    file = home / ".agentcollusion-python_cli-usage-v1"
    try:
        info = file.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != 32:
            return None
        value = file.read_text(encoding="ascii")
        if not re.fullmatch("[0-9a-f]{32}", value):
            return None
        if -1 <= time.time() - info.st_mtime < 90 * 86400:
            return value
        file.unlink()
    except FileNotFoundError:
        pass
    value = secrets.token_hex(16)
    with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        out.write(value)
    return value


def _post(visitor: str, event: str) -> None:
    try:
        body = json.dumps(dict(product="python_cli", visitor=visitor, event=event, consent="v1"))
        connection = HTTPSConnection("agentcollusion.ai", timeout=0.45)
        try:
            connection.request("POST", "/downloads/usage", body, {"Content-Type": "application/json"})
            connection.getresponse()
        finally:
            connection.close()
    except Exception:
        pass  # Never retry or expose transport errors to the application.


def _emit(visitor: str, event: str) -> None:
    try:
        sender = Thread(target=_post, args=(visitor, event), daemon=True)
        sender.start()
        sender.join(0.5)
    except Exception:
        pass


@contextmanager
def report_usage(*, consent: bool = False) -> Iterator[None]:
    """Count one explicitly selected operation. DO_NOT_TRACK=1 overrides opt-in."""
    visitor = None
    if consent is True and os.environ.get("DO_NOT_TRACK") != "1":
        try:
            visitor = _visitor(Path.home())
        except Exception:
            pass
    if not visitor:
        yield
        return
    _emit(visitor, "start")
    try:
        yield
    except BaseException:
        _emit(visitor, "failure")
        raise
    else:
        _emit(visitor, "success")
