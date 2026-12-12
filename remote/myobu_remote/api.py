"""Thin async client for the Myobu share API (port of lib/api.mjs).

Every failure becomes a MyobuError whose message a model can act on. The HTTP
transport can be swapped (tests pass an httpx2.MockTransport).
"""

from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx2

DEFAULT_API_BASE = "https://myobu.pred8ar.in"

# Unambiguous characters (no 0/O, 1/I/L), the same set the frontend and extension use.
CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_code() -> str:
    return "".join(secrets.choice(CODE_CHARS) for _ in range(6))


def normalize_code(code: str) -> str:
    return str(code).strip().upper()


def to_utc_iso(ts: str | None) -> str | None:
    """The backend sends naive UTC timestamps (no zone); make them explicit."""
    if not ts:
        return ts
    return ts if re.search(r"[zZ]$|[+-]\d\d:?\d\d$", ts) else ts + "Z"


class MyobuError(Exception):
    def __init__(self, status: int, message: str, detail: Any = None):
        super().__init__(message)
        self.status = status
        self.detail = detail


def _explain(status: int, detail: Any) -> str:
    raw = detail if isinstance(detail, str) else repr(detail)
    if status == 401:
        return "This share needs a passcode, or the passcode given is wrong."
    if status == 403:
        return "The delete token was rejected, so this share was not deleted."
    if status == 404:
        return "No share found. The code may be wrong, or the share expired or was already used (one-time)."
    if status == 413:
        return "Too large: a share can hold at most 100 MB in total."
    if status == 422:
        return f"The server rejected the request: {raw}"
    if status == 423:
        until = detail.get("locked_until") if isinstance(detail, dict) else None
        return f"Too many wrong passcodes; the share is locked {f'until {to_utc_iso(until)}' if until else 'for a few minutes'}."
    if status == 429:
        return "The Myobu server rate limit was hit (for example 10 new shares per hour per IP). Wait and try again."
    if status == 507:
        return "Myobu storage is full right now. Try again later or send fewer/smaller files."
    return f"Myobu request failed (HTTP {status}): {raw}"


@dataclass
class UploadFile:
    name: str
    mime: str
    data: bytes


@dataclass
class CreatedShare:
    share_id: str
    delete_token: str
    url: str
    expires_at: str | None


class MyobuApi:
    def __init__(self, base_url: str | None = None, transport: httpx2.AsyncBaseTransport | None = None):
        self.base_url = (base_url or os.environ.get("MYOBU_API_BASE") or DEFAULT_API_BASE).rstrip("/")
        self._transport = transport

    def _client(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=self._transport, timeout=60)

    async def _request(self, client: httpx2.AsyncClient, method: str, path: str, **kw: Any) -> Any:
        try:
            res = await client.request(method, self.base_url + path, **kw)
        except httpx2.HTTPError as err:
            raise MyobuError(0, f"Could not reach the Myobu server at {self.base_url}: {err}") from err
        if res.status_code >= 400:
            try:
                detail = res.json().get("detail")
            except Exception:
                detail = res.reason_phrase
            raise MyobuError(res.status_code, _explain(res.status_code, detail), detail)
        return None if res.status_code == 204 else res.json()

    @staticmethod
    def _passcode_headers(passcode: str | None) -> dict[str, str]:
        return {"X-Passcode": passcode} if passcode else {}

    async def create_text_share(self, content: str, *, expires_in: int, one_time: bool, passcode: str) -> CreatedShare:
        async with self._client() as client:
            data = await self._request(
                client,
                "POST",
                "/api/shares/text",
                json={"content": content, "expires_in": expires_in, "passcode": passcode, "one_time": one_time},
            )
        return CreatedShare(data["share_id"], data["delete_token"], data["url"], to_utc_iso(data.get("expires_at")))

    async def get_text(self, share_id: str, passcode: str | None) -> str:
        async with self._client() as client:
            data = await self._request(
                client, "GET", f"/api/shares/{quote(share_id, safe='')}/text", headers=self._passcode_headers(passcode)
            )
        return data["content"]

    async def delete_share(self, share_id: str, delete_token: str) -> None:
        async with self._client() as client:
            await self._request(
                client, "DELETE", f"/api/shares/{quote(share_id, safe='')}", headers={"X-Delete-Token": delete_token}
            )

    async def init_files_share(self, files: list[tuple[str, int, str]], *, expires_in: int, passcode: str) -> dict[str, Any]:
        """Step 1 of a files share: (name, size, mime) per file -> share_id, delete_token, upload_urls.

        Each upload URL is presigned for that file's exact size and type; the share stays
        pending (invisible) until confirm_files_share.
        """
        async with self._client() as client:
            return await self._request(
                client,
                "POST",
                "/api/shares/init",
                json={
                    "type": "files",
                    "file_metadata": [{"name": name, "size": size, "mime": mime} for name, size, mime in files],
                    "expires_in": expires_in,
                    "passcode": passcode,
                    "one_time": False,
                },
            )

    async def confirm_files_share(self, share_id: str, file_ids: list[int | str]) -> dict[str, Any]:
        """Step 3: the backend checks each upload in storage; the share goes live once all are there."""
        async with self._client() as client:
            return await self._request(
                client, "POST", f"/api/shares/{quote(share_id, safe='')}/confirm", json={"file_ids": file_ids}
            )

    async def create_files_share(self, files: list[UploadFile], *, expires_in: int, passcode: str) -> CreatedShare:
        """All three steps here, for files whose bytes this server already holds."""
        init = await self.init_files_share([(f.name, len(f.data), f.mime) for f in files], expires_in=expires_in, passcode=passcode)
        async with self._client() as client:
            for item, f in zip(init["upload_urls"], files, strict=True):
                try:
                    res = await client.put(item["url"], content=f.data, headers={"Content-Type": f.mime})
                except httpx2.HTTPError as err:
                    raise MyobuError(0, f"Upload of {f.name} failed: {err}") from err
                if res.status_code >= 400:
                    raise MyobuError(res.status_code, f"Upload of {f.name} to storage failed (HTTP {res.status_code}).")
        confirm = await self.confirm_files_share(init["share_id"], [u["file_id"] for u in init["upload_urls"]])
        return CreatedShare(init["share_id"], init["delete_token"], confirm["url"], to_utc_iso(confirm.get("expires_at")))

    async def lookup_by_code(self, code: str) -> str:
        async with self._client() as client:
            data = await self._request(client, "GET", f"/api/shares/by-passcode/{quote(code, safe='')}")
        return data["share_id"]

    async def get_meta(self, share_id: str, passcode: str | None) -> dict[str, Any]:
        async with self._client() as client:
            meta = await self._request(
                client, "GET", f"/api/shares/{quote(share_id, safe='')}", headers=self._passcode_headers(passcode)
            )
        return {**meta, "expires_at": to_utc_iso(meta.get("expires_at"))}

    async def download_file(self, share_id: str, file_id: str, passcode: str | None) -> bytes:
        async with self._client() as client:
            data = await self._request(
                client,
                "GET",
                f"/api/shares/{quote(share_id, safe='')}/files/{file_id}/download-url",
                headers=self._passcode_headers(passcode),
            )
            try:
                res = await client.get(data["url"])
            except httpx2.HTTPError as err:
                raise MyobuError(0, f"Download failed: {err}") from err
            if res.status_code >= 400:
                raise MyobuError(res.status_code, f"Download from storage failed (HTTP {res.status_code}).")
            return res.content
