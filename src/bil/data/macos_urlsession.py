"""Native macOS ``Foundation.URLSession`` HTTP transport (#944, #945).

On macOS, Apple's built-in ``Foundation.URLSession`` (Network.framework) speaks native TLS 1.3 and
HTTP/2 cleanly without third-party dependencies or TLS spoofing. Diagnostics under #944 showed that
``curl`` (LibreSSL 3.3.6 / SecureTransport) and Python ``urllib``/``requests`` (OpenSSL 3.5) time
out on ``stats.nba.com/stats/*`` and receive 403 on ``cdn.nba.com/static/json/liveData/*`` from the
maintainer's Mac mini, while standard ``Foundation.URLSession`` receives HTTP 200 across all ten
endpoints in 60-960 ms.

This module compiles a small, self-contained Swift CLI once (cached by SHA-256 of its source) and
invokes it per request with an ephemeral ``URLSessionConfiguration`` (no cookies or disk cache).
By default it enforces the ADR-0051 HTTPS host allow-list on both the initial URL and any redirect.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from bil.data.local_capture import ALLOWED_HOST_SUFFIXES, ALLOWED_HOSTS, host_allowed

_SWIFT_SOURCE = r"""
import Foundation

struct RequestSpec: Decodable {
    let url: String
    let headers: [String: String]
    let timeout: Double
    let follow_redirects: Bool
    let max_redirs: Int
    let allowed_hosts: [String]?
    let allowed_suffixes: [String]?
    let https_only: Bool
}

struct ResponseMeta: Encodable {
    let status: Int
    let headers: [String: String]
    let final_url: String
    let elapsed_seconds: Double
    let redirects: Int
    let error: String?
    let error_code: Int
}

final class RedirectDelegate: NSObject, URLSessionTaskDelegate {
    let followRedirects: Bool
    let maxRedirs: Int
    let allowedHosts: Set<String>?
    let allowedSuffixes: [String]
    let httpsOnly: Bool
    var redirectCount: Int = 0
    var redirectError: String? = nil

    init(
        followRedirects: Bool,
        maxRedirs: Int,
        allowedHosts: [String]?,
        allowedSuffixes: [String]?,
        httpsOnly: Bool
    ) {
        self.followRedirects = followRedirects
        self.maxRedirs = maxRedirs
        self.allowedHosts = allowedHosts.map { Set($0.map { $0.lowercased() }) }
        self.allowedSuffixes = (allowedSuffixes ?? []).map { $0.lowercased() }
        self.httpsOnly = httpsOnly
    }

    private func isAllowed(_ url: URL) -> Bool {
        let scheme = (url.scheme ?? "").lowercased()
        if httpsOnly && scheme != "https" { return false }
        if scheme != "https" && scheme != "http" { return false }
        guard let hosts = allowedHosts else { return true }
        let host = (url.host ?? "").lowercased()
        if hosts.contains(host) { return true }
        return allowedSuffixes.contains { suf in
            host.hasSuffix(suf) && host.count > suf.count
        }
    }

    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        if !followRedirects {
            completionHandler(nil)
            return
        }
        guard let target = request.url else {
            redirectError = "redirect missing target URL"
            completionHandler(nil)
            return
        }
        if !isAllowed(target) {
            redirectError = "redirect target outside allowed hosts: \(target.absoluteString)"
            completionHandler(nil)
            return
        }
        redirectCount += 1
        if redirectCount > maxRedirs {
            redirectError = "too many redirects (>\(maxRedirs))"
            completionHandler(nil)
            return
        }
        completionHandler(request)
    }
}

func emit(_ meta: ResponseMeta) -> Never {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    if let data = try? encoder.encode(meta), let text = String(data: data, encoding: .utf8) {
        FileHandle.standardOutput.write(Data((text + "\n").utf8))
    }
    exit(0)
}

let args = CommandLine.arguments
guard args.count == 3, args[1] == "--body-out" else {
    FileHandle.standardError.write(Data("usage: bil-urlsession --body-out PATH\n".utf8))
    exit(64)
}
let bodyOut = URL(fileURLWithPath: args[2])
let stdinData = FileHandle.standardInput.readDataToEndOfFile()
guard let spec = try? JSONDecoder().decode(RequestSpec.self, from: stdinData),
      let targetURL = URL(string: spec.url)
else {
    emit(ResponseMeta(
        status: 0, headers: [:], final_url: "", elapsed_seconds: 0.0,
        redirects: 0, error: "invalid request JSON or URL", error_code: -1
    ))
}

let config = URLSessionConfiguration.ephemeral
config.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
config.urlCache = nil
config.httpCookieStorage = nil
config.httpShouldSetCookies = false
config.timeoutIntervalForRequest = spec.timeout
config.timeoutIntervalForResource = spec.timeout

let delegate = RedirectDelegate(
    followRedirects: spec.follow_redirects,
    maxRedirs: spec.max_redirs,
    allowedHosts: spec.allowed_hosts,
    allowedSuffixes: spec.allowed_suffixes,
    httpsOnly: spec.https_only
)
let session = URLSession(configuration: config, delegate: delegate, delegateQueue: nil)

var req = URLRequest(url: targetURL)
req.httpMethod = "GET"
for (k, v) in spec.headers {
    req.setValue(v, forHTTPHeaderField: k)
}

let sem = DispatchSemaphore(value: 0)
let t0 = Date()
var outMeta: ResponseMeta? = nil

let task = session.dataTask(with: req) { data, response, error in
    let elapsed = Date().timeIntervalSince(t0)
    if let redirErr = delegate.redirectError {
        outMeta = ResponseMeta(
            status: 0, headers: [:], final_url: spec.url, elapsed_seconds: elapsed,
            redirects: delegate.redirectCount, error: redirErr, error_code: 47
        )
    } else if let nsErr = error as NSError? {
        outMeta = ResponseMeta(
            status: 0, headers: [:], final_url: spec.url, elapsed_seconds: elapsed,
            redirects: delegate.redirectCount, error: nsErr.localizedDescription,
            error_code: nsErr.code
        )
    } else if let http = response as? HTTPURLResponse {
        var hdrs: [String: String] = [:]
        for (k, v) in http.allHeaderFields {
            hdrs[String(describing: k).lowercased()] = String(describing: v)
        }
        do {
            try (data ?? Data()).write(to: bodyOut, options: .atomic)
            outMeta = ResponseMeta(
                status: http.statusCode,
                headers: hdrs,
                final_url: http.url?.absoluteString ?? spec.url,
                elapsed_seconds: elapsed,
                redirects: delegate.redirectCount,
                error: nil,
                error_code: 0
            )
        } catch {
            outMeta = ResponseMeta(
                status: 0, headers: [:], final_url: spec.url, elapsed_seconds: elapsed,
                redirects: delegate.redirectCount, error: "write body failed: \(error)",
                error_code: -2
            )
        }
    } else {
        outMeta = ResponseMeta(
            status: 0, headers: [:], final_url: spec.url, elapsed_seconds: elapsed,
            redirects: delegate.redirectCount, error: "non-HTTP response", error_code: -3
        )
    }
    sem.signal()
}
task.resume()
sem.wait()
session.invalidateAndCancel()
emit(outMeta!)
"""

_SOURCE_HASH = hashlib.sha256(_SWIFT_SOURCE.encode("utf-8")).hexdigest()[:16]


class URLSessionError(RuntimeError):
    """Raised when a macOS URLSession request fails or violates policy."""

    def __init__(self, message: str, *, error_code: int = 0) -> None:
        super().__init__(message)
        self.error_code = error_code


class URLSessionUnavailableError(URLSessionError):
    """Raised when native macOS Foundation.URLSession cannot be used on this host."""


@dataclass(frozen=True)
class URLSessionResponse:
    status: int
    body: bytes
    headers: dict[str, str]
    final_url: str
    elapsed_seconds: float
    redirects: int = 0


def is_available() -> bool:
    """Return True when running on macOS with ``swiftc`` available."""
    return sys.platform == "darwin" and shutil.which("swiftc") is not None


def _default_cache_dir() -> Path:
    override = os.environ.get("BIL_URLSESSION_CACHE_DIR")
    if override:
        return Path(override)
    return Path.home() / "Library" / "Caches" / "bil-urlsession"


def ensure_helper_binary(cache_dir: Path | None = None) -> Path:
    """Compile and cache the small Swift URLSession helper binary (once per source hash)."""
    if not is_available():
        raise URLSessionUnavailableError(
            "Foundation.URLSession transport requires macOS with swiftc installed"
        )
    root = cache_dir or _default_cache_dir()
    existed = root.exists()
    root.mkdir(parents=True, exist_ok=True)
    if not existed:
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
    binary = root / f"bil-urlsession-{_SOURCE_HASH}"
    if binary.is_file() and os.access(binary, os.X_OK):
        return binary
    swiftc = shutil.which("swiftc")
    assert swiftc is not None
    with tempfile.TemporaryDirectory(dir=root, prefix=".build-") as tmp:
        src = Path(tmp) / "main.swift"
        out = Path(tmp) / "helper"
        src.write_text(_SWIFT_SOURCE, encoding="utf-8")
        try:
            done = subprocess.run(  # noqa: S603
                [swiftc, "-O", "-o", str(out), str(src)],
                capture_output=True,
                text=True,
                timeout=60.0,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise URLSessionError(
                "compiling URLSession helper timed out", error_code=-1001
            ) from exc
        if done.returncode != 0:
            raise URLSessionError(f"failed to compile URLSession helper: {done.stderr.strip()}")
        os.chmod(out, 0o700)
        os.replace(out, binary)
    return binary


def urlsession_fetch(
    url: str,
    headers: Mapping[str, str] | None = None,
    timeout: float = 30.0,
    *,
    follow_redirects: bool = False,
    max_redirs: int = 5,
    enforce_allowlist: bool = True,
    https_only: bool | None = None,
    extra_allowed_hosts: tuple[str, ...] = (),
    cache_dir: Path | None = None,
) -> URLSessionResponse:
    """Execute one HTTP GET via Apple's native ``Foundation.URLSession``."""
    parsed = urlparse(url)
    require_https = enforce_allowlist if https_only is None else https_only
    if parsed.scheme not in ("https", "http"):
        raise URLSessionError(f"unsupported URL scheme: {url}")
    if require_https and parsed.scheme != "https":
        raise URLSessionError(f"HTTPS required: {url}")
    extra_lower = frozenset(h.lower() for h in extra_allowed_hosts)
    if enforce_allowlist and not (
        host_allowed(url) or (parsed.hostname or "").lower() in extra_lower
    ):
        raise URLSessionError(f"host not in ADR-0051 allow-list: {url}")
    binary = ensure_helper_binary(cache_dir=cache_dir)
    allowed_list = sorted(ALLOWED_HOSTS | extra_lower) if enforce_allowlist else None
    spec: dict[str, Any] = {
        "url": url,
        "headers": dict(headers or {}),
        "timeout": float(timeout),
        "follow_redirects": bool(follow_redirects),
        "max_redirs": int(max_redirs),
        "allowed_hosts": allowed_list,
        "allowed_suffixes": list(ALLOWED_HOST_SUFFIXES) if enforce_allowlist else None,
        "https_only": bool(require_https),
    }
    with tempfile.TemporaryDirectory(prefix="bil-urlsession-resp-") as tmp:
        body_path = Path(tmp) / "body.bin"
        try:
            done = subprocess.run(  # noqa: S603
                [str(binary), "--body-out", str(body_path)],
                input=json.dumps(spec).encode("utf-8"),
                capture_output=True,
                timeout=max(timeout + 15.0, 20.0),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise URLSessionError("URLSession helper timed out", error_code=-1001) from exc
        if done.returncode != 0:
            stderr = done.stderr.decode("utf-8", errors="replace").strip()
            raise URLSessionError(f"URLSession helper exited {done.returncode}: {stderr}")
        try:
            meta = json.loads(done.stdout.decode("utf-8"))
        except ValueError as exc:
            raise URLSessionError("URLSession helper emitted invalid JSON") from exc
        if meta.get("error"):
            code = int(meta.get("error_code") or 0)
            raise URLSessionError(f"URLSession error ({code}): {meta['error']}", error_code=code)
        final_url = str(meta.get("final_url") or url)
        final_host = (urlparse(final_url).hostname or "").lower()
        if enforce_allowlist and not (host_allowed(final_url) or final_host in extra_lower):
            raise URLSessionError(f"final URL outside ADR-0051 allow-list: {final_url}")
        body = body_path.read_bytes() if body_path.exists() else b""
        hdrs = {str(k).lower(): str(v) for k, v in (meta.get("headers") or {}).items()}
        return URLSessionResponse(
            status=int(meta["status"]),
            body=body,
            headers=hdrs,
            final_url=final_url,
            elapsed_seconds=float(meta.get("elapsed_seconds") or 0.0),
            redirects=int(meta.get("redirects") or 0),
        )
