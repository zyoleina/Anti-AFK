"""Async stdlib-only Discord Webhook notifier (urllib.request, 5s timeout, masked URLs)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import queue
import re
import ssl
import threading
import time
from typing import Any, Callable, Optional
import urllib.error
from urllib.parse import parse_qs, urlparse
import urllib.request

from app import __version__

WEBHOOK_TIMEOUT_SEC = 5.0
MAX_RETRY_AFTER_SEC = 30.0
MAX_EMBED_TITLE_LEN = 256
MAX_EMBED_DESC_LEN = 2000
MAX_EMBED_TOTAL_LEN = 6000

_ALLOWED_HOSTS: frozenset[str] = frozenset(
    {
        "discord.com",
        "discordapp.com",
        "canary.discord.com",
        "ptb.discord.com",
    }
)
_WEBHOOK_PATH_RE = re.compile(r"^/api(?:/v\d+)?/webhooks/\d+/[A-Za-z0-9_-]{10,}$")
_ALLOWED_QUERY_PARAMS = frozenset({"wait", "thread_id"})

_EMBED_COLORS: dict[str, int] = {
    "session": 0x34D399,
    "afk_action": 0x60A5FA,
    "ram_cleaner": 0xA78BFA,
    "reconnect": 0xFBBF24,
    "macro": 0x38BDF8,
    "heartbeat": 0x94A3B8,
    "test": 0xF4F4F5,
}


def is_valid_discord_webhook_url(url: str) -> bool:
    """Validate that a webhook URL is an official HTTPS Discord webhook endpoint."""
    if not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        return False
    try:
        parsed = urlparse(cleaned)
    except Exception:
        return False
    if parsed.scheme != "https":
        return False
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        return False
    if parsed.port is not None or ":" in parsed.netloc:
        return False
    if (parsed.hostname or "").lower() not in _ALLOWED_HOSTS:
        return False
    if not _WEBHOOK_PATH_RE.fullmatch(parsed.path):
        return False
    if parsed.query:
        try:
            qs = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
        except ValueError:
            return False
        for key, values in qs.items():
            if key not in _ALLOWED_QUERY_PARAMS or len(values) != 1:
                return False
            val = values[0]
            if key == "wait" and val.lower() not in ("true", "false"):
                return False
            if key == "thread_id" and (not val.isascii() or not val.isdigit()):
                return False
    return True


def mask_webhook_url(url: str) -> str:
    """Return a log-safe masked representation of a webhook URL (never exposes token)."""
    cleaned = (url or "").strip()
    if not cleaned:
        return "<not set>"
    try:
        parsed = urlparse(cleaned)
        parts = [p for p in parsed.path.split("/") if p]
        if "webhooks" in parts:
            idx = parts.index("webhooks")
            if len(parts) >= idx + 3:
                wid = parts[idx + 1]
                wid_short = wid[:4] + "…" if len(wid) > 4 else wid
                return f"{parsed.scheme}://{parsed.hostname}/api/webhooks/{wid_short}/••••"
        return f"{parsed.scheme}://{parsed.hostname}/••••"
    except Exception:
        return "<masked-webhook>"


def _truncate(text: str, max_len: int) -> str:
    s = str(text)
    if len(s) <= max_len:
        return s
    if max_len <= 1:
        return s[:max_len]
    return s[: max_len - 1] + "…"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject HTTP 3xx redirects on webhook POST requests."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Redirects blocked", headers, fp)


def _build_hardened_opener() -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context()
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ctx),
        _NoRedirectHandler(),
    )


def build_embed_payload(
    category: str,
    title: str,
    description: str,
    *,
    fields: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Construct a clean, length-capped Discord webhook JSON embed payload."""
    footer_text = f"Roblox Anti-AFK v{__version__}"
    safe_title = _truncate(title, MAX_EMBED_TITLE_LEN)
    safe_desc = _truncate(description, MAX_EMBED_DESC_LEN)

    budget = MAX_EMBED_TOTAL_LEN - len(footer_text) - len(safe_title)
    if len(safe_desc) > budget:
        safe_desc = _truncate(safe_desc, max(0, budget))
    budget -= len(safe_desc)

    embed: dict[str, Any] = {
        "title": safe_title,
        "description": safe_desc,
        "color": _EMBED_COLORS.get(category, 0x94A3B8),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "footer": {"text": footer_text},
    }
    if fields:
        safe_fields: list[dict[str, Any]] = []
        for fld in fields[:25]:
            if budget <= 0:
                break
            f_name = _truncate(fld.get("name", ""), min(256, budget))
            budget -= len(f_name)
            if budget <= 0:
                break
            f_val = _truncate(fld.get("value", ""), min(1024, budget))
            budget -= len(f_val)
            safe_fields.append(
                {
                    "name": f_name,
                    "value": f_val,
                    "inline": bool(fld.get("inline", False)),
                }
            )
        if safe_fields:
            embed["fields"] = safe_fields

    return {
        "username": "Roblox Anti-AFK",
        "embeds": [embed],
    }


def _parse_retry_after(headers: Any) -> float:
    if headers is None:
        return 1.0
    raw = headers.get("Retry-After") if hasattr(headers, "get") else None
    if raw is None:
        return 1.0
    try:
        val = float(str(raw).strip())
        if val != val or val <= 0:
            return 1.0
        return min(val, MAX_RETRY_AFTER_SEC)
    except Exception:
        return 1.0


def post_webhook_payload(
    url: str,
    payload: dict[str, Any],
    *,
    timeout: float = WEBHOOK_TIMEOUT_SEC,
    urlopen_fn: Any = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    stop_event: Optional[threading.Event] = None,
) -> tuple[bool, str]:
    """Synchronously POST a Discord embed JSON payload; never exposes full URL in return message."""
    if not is_valid_discord_webhook_url(url):
        return False, "Invalid Discord webhook URL (must be https://discord.com/api/webhooks/...)."

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url.strip(),
        data=body,
        headers={
            "Content-Type": "application/json",
            "User-Agent": f"RobloxAntiAFK/{__version__}",
        },
        method="POST",
    )

    def _open(request: urllib.request.Request) -> Any:
        if urlopen_fn is not None:
            return urlopen_fn(request, timeout=timeout)
        return _build_hardened_opener().open(request, timeout=timeout)

    for attempt in range(2):
        try:
            with _open(req) as resp:
                status = getattr(resp, "status", 204)
                if 200 <= int(status) < 300:
                    return True, f"Webhook delivered ({mask_webhook_url(url)})."
                return False, f"Webhook returned HTTP {status}."
        except urllib.error.HTTPError as exc:
            code = exc.code
            headers = exc.headers
            try:
                exc.close()
            except Exception:
                pass
            if code == 429 and attempt == 0:
                delay = _parse_retry_after(headers)
                if stop_event is not None:
                    if stop_event.wait(timeout=delay):
                        return False, "Webhook aborted during rate-limit backoff."
                else:
                    sleep_fn(delay)
                continue
            return False, f"Webhook failed (HTTP {code})."
        except Exception as exc:
            return False, f"Webhook failed ({type(exc).__name__})."
    return False, "Webhook rate-limited (HTTP 429)."


class WebhookNotifier:
    """Non-blocking background worker delivering Discord embeds via stdlib urllib."""

    def __init__(
        self,
        *,
        on_log: Optional[Callable[[str], None]] = None,
        urlopen_fn: Any = None,
    ) -> None:
        self._on_log = on_log
        self._urlopen = urlopen_fn
        self._queue: queue.Queue[Optional[tuple[str, dict[str, Any], Optional[Callable[[bool, str], None]]]]] = (
            queue.Queue(maxsize=32)
        )
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._worker: Optional[threading.Thread] = None

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._stop_event.is_set():
                return
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._run_loop, name="AntiAFK-Webhook", daemon=True
                )
                self._worker.start()

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                self._queue.task_done()
                break
            url, payload, callback = item
            ok, msg = post_webhook_payload(
                url,
                payload,
                urlopen_fn=self._urlopen,
                stop_event=self._stop_event,
            )
            if callback is not None:
                try:
                    callback(ok, msg)
                except Exception:
                    pass
            elif not ok and self._on_log is not None:
                try:
                    self._on_log(msg)
                except Exception:
                    pass
            self._queue.task_done()

    def notify(
        self,
        url: str,
        category: str,
        title: str,
        description: str,
        *,
        fields: Optional[list[dict[str, Any]]] = None,
        on_done: Optional[Callable[[bool, str], None]] = None,
    ) -> bool:
        """Queue an embed asynchronously. Drops gracefully if queue is full or stopped."""
        if self._stop_event.is_set() or not is_valid_discord_webhook_url(url):
            if on_done is not None:
                on_done(False, "Invalid Discord webhook URL.")
            return False
        payload = build_embed_payload(category, title, description, fields=fields)
        self._ensure_worker()
        try:
            self._queue.put_nowait((url.strip(), payload, on_done))
            return True
        except queue.Full:
            if on_done is not None:
                on_done(False, "Webhook queue full; notification skipped.")
            return False

    def send_test(
        self,
        url: str,
        on_done: Optional[Callable[[bool, str], None]] = None,
    ) -> bool:
        """Send a test embed asynchronously."""
        return self.notify(
            url,
            "test",
            "Test Alert",
            f"Discord webhook connection from Roblox Anti-AFK v{__version__} is working.",
            on_done=on_done,
        )

    def shutdown(self) -> None:
        """Stop background webhook worker cleanly."""
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        with self._lock:
            worker = self._worker
            self._worker = None
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=1.5)
