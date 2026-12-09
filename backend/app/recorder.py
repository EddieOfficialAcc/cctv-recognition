"""Read-only Dahua and Hikvision snapshot adapters."""
from functools import cached_property
import ipaddress
import logging
import os
from pathlib import Path
import re
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.request import (
    HTTPDigestAuthHandler, HTTPPasswordMgrWithDefaultRealm, HTTPRedirectHandler,
    OpenerDirector, ProxyHandler, build_opener,
)
from urllib.parse import quote, urlsplit

os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")

import cv2

from app.inspection import MAX_UPLOAD_BYTES
from app.snapshot_storage import DEFAULT_SNAPSHOT_DIR
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

MAX_CHANNELS = 256
logger = logging.getLogger(__name__)


class RecorderSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SCHEDULED_INSPECTION_",
        env_file=Path(__file__).resolve().parents[1] / ".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    dahau_password: SecretStr = SecretStr("")
    hikvision_password: SecretStr = SecretStr("")
    snapshot_dir: Path = DEFAULT_SNAPSHOT_DIR
    capture_concurrency: int = Field(default=4, ge=1, le=16)
    capture_source: Literal["snapshot_api", "rtsp"] = "snapshot_api"
    rtsp_port: int = Field(default=554, ge=1, le=65535)
    rtsp_stream: Literal["main", "sub"] = "main"
    rtsp_timeout_seconds: int = Field(default=8, ge=1, le=30)
    rtsp_fallback_enabled: bool = True
    dahau_capture_source: Literal["snapshot_api", "rtsp"] | None = None
    hikvision_capture_source: Literal["snapshot_api", "rtsp"] | None = None
    dahau_rtsp_port: int | None = Field(default=None, ge=1, le=65535)
    hikvision_rtsp_port: int | None = Field(default=None, ge=1, le=65535)
    dahau_rtsp_stream: Literal["main", "sub"] | None = None
    hikvision_rtsp_stream: Literal["main", "sub"] | None = None


class RecorderError(RuntimeError):
    pass


class RecorderAuthenticationError(RecorderError):
    pass


class RecorderConnectionError(RecorderError):
    pass


class RecorderChannelNotFoundError(RecorderError):
    pass


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, "Redirect refused", headers, fp)


def _address(value: str) -> str:
    value = value.strip()
    port = "81"
    if value.startswith("["):
        match = re.fullmatch(r"\[([^\]]+)\](?::([0-9]{1,5}))?", value)
        if match is None:
            raise RecorderError("Invalid internal IP address or port.")
        value, port = match[1], match[2] or port
    elif value.count(":") == 1:
        value, port = value.split(":")
    try:
        address = ipaddress.ip_address(value)
        if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            raise ValueError
    except ValueError:
        raise RecorderError("Invalid internal IP address or port.") from None
    host = f"[{address}]" if address.version == 6 else str(address)
    return f"{host}:{int(port)}"


class Recorder:
    def __init__(
        self, internal_ip: str, username: str, password: str, brand: str = "DAHAU", *,
        capture_source: Literal["snapshot_api", "rtsp"] | None = None,
        capture_stream: Literal["main", "sub"] | None = None,
    ):
        if not username.strip() or not password.strip():
            raise RecorderError("Recorder credentials are incomplete.")
        self.base = f"http://{_address(internal_ip)}"
        self.brand = brand.strip().upper()
        self.username = username.strip()
        self.password = password
        self.settings = RecorderSettings()
        self._capture_source = capture_source
        self._capture_stream = capture_stream
        self.rtsp_fallback_reason = ""
        manager = HTTPPasswordMgrWithDefaultRealm()
        manager.add_password(None, self.base, self.username, password)
        self._password_manager = manager

    @property
    def capture_source(self) -> Literal["snapshot_api", "rtsp"]:
        brand = self.brand.lower()
        return self._capture_source or getattr(self.settings, f"{brand}_capture_source", None) or self.settings.capture_source

    @property
    def capture_stream(self) -> Literal["main", "sub"] | None:
        if self.capture_source != "rtsp":
            return None
        brand = self.brand.lower()
        return self._capture_stream or getattr(self.settings, f"{brand}_rtsp_stream", None) or self.settings.rtsp_stream

    @property
    def rtsp_port(self) -> int:
        brand = self.brand.lower()
        return getattr(self.settings, f"{brand}_rtsp_port", None) or self.settings.rtsp_port

    @cached_property
    def opener(self) -> OpenerDirector:
        # build_opener loads Windows TLS certificates even for HTTP-only cameras.
        return build_opener(ProxyHandler({}), RejectRedirects(), HTTPDigestAuthHandler(self._password_manager))

    def _get(self, path: str, limit: int) -> bytes:
        try:
            with self.opener.open(self.base + path, timeout=10) as response:
                body = response.read(limit + 1)
                if len(body) > limit:
                    raise RecorderError("Recorder response exceeded the size limit.")
                return body
        except HTTPError as error:
            if error.code == 401:
                raise RecorderAuthenticationError("Recorder authentication failed or digest is unsupported.") from None
            if error.code == 404:
                raise RecorderChannelNotFoundError("Recorder returned HTTP 404.") from None
            raise RecorderError(f"Recorder returned HTTP {error.code}.") from None
        except (URLError, OSError):
            raise RecorderConnectionError("Recorder request failed or timed out.") from None
        except ValueError:
            raise RecorderError("Recorder request failed or timed out.") from None

    def snapshot(self, channel: int, *, canonical_only: bool = False,
                 allow_rtsp_fallback: bool = False) -> bytes:
        if not 1 <= channel <= MAX_CHANNELS:
            raise RecorderError("Invalid channel number.")
        if self.capture_source == "rtsp":
            return self._rtsp_snapshot(channel)
        try:
            if self.brand == "HIKVISION":
                paths = (
                    f"/ISAPI/Streaming/channels/{channel * 100 + 1}/picture",
                    f"/ISAPI/Streaming/channels/{channel}/picture",
                )
                for path in paths[:1] if canonical_only else paths:
                    try:
                        return self._get(path, MAX_UPLOAD_BYTES)
                    except RecorderChannelNotFoundError:
                        continue
                raise RecorderChannelNotFoundError("Recorder returned HTTP 404 for the configured channel.")
            return self._get(f"/cgi-bin/snapshot.cgi?channel={channel}", MAX_UPLOAD_BYTES)
        except RecorderConnectionError as error:
            if not allow_rtsp_fallback or not self.settings.rtsp_fallback_enabled:
                raise
            self.rtsp_fallback_reason = str(error)
            self._capture_source = "rtsp"
            logger.warning(
                "HTTP snapshot connection failed for %s; using RTSP for this capture and remaining recorder channels.",
                self.base,
            )
            return self._rtsp_snapshot(channel)

    def _rtsp_snapshot(self, channel: int) -> bytes:
        address = urlsplit(self.base).hostname
        if address is None:
            raise RecorderError("Invalid recorder address for RTSP capture.")
        host = f"[{address}]" if ":" in address else address
        credentials = f"{quote(self.username, safe='')}:{quote(self.password, safe='')}@"
        stream = 1 if self.capture_stream == "main" else 2
        if self.brand == "HIKVISION":
            path = f"/Streaming/Channels/{channel * 100 + stream}"
        else:
            subtype = 0 if self.capture_stream == "main" else 1
            path = f"/cam/realmonitor?channel={channel}&subtype={subtype}"
        url = f"rtsp://{credentials}{host}:{self.rtsp_port}{path}"
        timeout_ms = self.settings.rtsp_timeout_seconds * 1000
        options = [
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, timeout_ms,
            cv2.CAP_PROP_READ_TIMEOUT_MSEC, timeout_ms,
        ]
        capture = None
        try:
            capture = cv2.VideoCapture(url, cv2.CAP_FFMPEG, options)
            if not capture.isOpened():
                raise RecorderError("RTSP stream could not be opened.")
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            frame = None
            for _ in range(3):
                ok, current = capture.read()
                if not ok or current is None:
                    break
                frame = current
            if frame is None:
                raise RecorderError("RTSP stream opened but returned no video frame.")
            ok, encoded = cv2.imencode(".jpg", frame)
            if not ok:
                raise RecorderError("RTSP video frame could not be encoded.")
            return encoded.tobytes()
        except cv2.error:
            raise RecorderError("RTSP capture failed. Check stream access and backend FFmpeg support.") from None
        finally:
            if capture is not None:
                capture.release()
