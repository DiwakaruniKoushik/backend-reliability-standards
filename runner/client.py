"""HTTP client for the runner endpoints.

Plain HTTPS requests, outbound only. No WebSocket and no inbound port, because
the machine this runs on is behind NAT and quite likely a corporate proxy -- an
ordinary long-lived GET is the one thing that reliably survives both.
"""
from __future__ import annotations

from typing import Any, Optional

import httpx


class PairingRejected(RuntimeError):
    """The server refused the pairing code, and said why."""


def _raise_for_status(r: httpx.Response) -> None:
    """Raise with the SERVER's explanation, not httpx's status line.

    httpx's own message is "Client error '400 Bad Request' for url ..." plus a
    link to MDN, which tells the user nothing about what to do. The API already
    answers that -- "the code has expired", "already used", "not recognised" --
    so surface it and drop the rest.
    """
    if r.is_success:
        return
    detail = ""
    try:
        body = r.json()
        detail = body.get("detail") if isinstance(body, dict) else ""
        if isinstance(detail, list):                    # FastAPI validation
            detail = "; ".join(str(d.get("msg", d)) for d in detail)
    except Exception:                                            # noqa: BLE001
        detail = (r.text or "").strip()[:300]
    raise PairingRejected(detail or f"{r.status_code} {r.reason_phrase}")


class RunnerClient:
    def __init__(self, server_url: str, token: Optional[str] = None,
                 timeout: float = 120.0):
        # The configured URL may or may not already carry the /api/v1 prefix;
        # accepting both means a user pasting either form gets a working runner
        # instead of a 404 they have to diagnose.
        base = server_url.rstrip("/")
        if not base.endswith("/api/v1"):
            base += "/api/v1"
        self.base = base
        self.token = token
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def pair(self, code: str, hostname: str,
             capabilities: dict[str, Any]) -> dict[str, Any]:
        r = httpx.post(f"{self.base}/runner/pair", timeout=self.timeout,
                       json={"code": code, "hostname": hostname,
                             "capabilities": capabilities})
        _raise_for_status(r)
        return r.json()

    def poll(self, wait: float) -> Optional[dict[str, Any]]:
        """Long-poll for a job. None means the wait expired with nothing queued.

        The read timeout has to exceed `wait` or the client would abort the very
        request it asked the server to hold open.
        """
        r = httpx.get(f"{self.base}/runner/jobs", params={"wait": wait},
                      headers=self._headers(), timeout=wait + 30)
        if r.status_code == 204:
            return None
        r.raise_for_status()
        return r.json()

    def progress(self, job_id: str, done: int, total: int) -> None:
        httpx.post(f"{self.base}/runner/jobs/{job_id}/progress",
                   headers=self._headers(), json={"done": done, "total": total},
                   timeout=self.timeout).raise_for_status()

    def result(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        r = httpx.post(f"{self.base}/runner/jobs/{job_id}/result",
                       headers=self._headers(), json=payload,
                       timeout=max(self.timeout, 300))
        r.raise_for_status()
        return r.json()

    def fail(self, job_id: str, error: str) -> None:
        """Report a job this machine could not run.

        Best-effort: if reporting the failure also fails there is nothing useful
        left to do, and the server's stale sweep will requeue the job anyway.
        """
        try:
            httpx.post(f"{self.base}/runner/jobs/{job_id}/fail",
                       headers=self._headers(), json={"error": error[:2000]},
                       timeout=self.timeout)
        except Exception:                                        # noqa: BLE001
            pass
