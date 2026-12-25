"""Minimal stdlib FastCGI client: run one script on a PHP-FPM pool."""

import socket
import struct

BEGIN_REQUEST, END_REQUEST, PARAMS, STDIN, STDOUT, STDERR = 1, 3, 4, 5, 6, 7


def _record(kind, content=b""):
    return struct.pack("!BBHHBx", 1, kind, 1, len(content), 0) + content


def _pair(name, value):
    name, value = name.encode(), value.encode()
    # The four-byte length form is valid for every length, so always use it.
    return struct.pack("!II", len(name) | 1 << 31, len(value) | 1 << 31) + name + value


def run_script(host, script, query="", extra=None, port=9000, timeout=60):
    """Run `script` (a path as the pool sees it) and return the response body.

    `extra` are more CGI params. A web server never forwards any of a client's choice."""
    script = str(script)
    params = {
        "SCRIPT_FILENAME": script,
        "SCRIPT_NAME": script,
        "REQUEST_URI": script,
        "REQUEST_METHOD": "GET",
        "QUERY_STRING": query,
        "SERVER_PROTOCOL": "HTTP/1.1",
        "GATEWAY_INTERFACE": "CGI/1.1",
        **(extra or {}),
    }
    request = (
        _record(BEGIN_REQUEST, struct.pack("!HB5x", 1, 0))  # responder, no keep-alive
        + _record(PARAMS, b"".join(_pair(*item) for item in params.items()))
        + _record(PARAMS)
        + _record(STDIN)
    )
    output = {STDOUT: b"", STDERR: b"", END_REQUEST: b""}

    with socket.create_connection((host, port), timeout=timeout) as connection:
        connection.sendall(request)
        with connection.makefile("rb") as stream:
            while not output[END_REQUEST]:
                header = stream.read(8)
                if len(header) < 8:
                    raise RuntimeError(f"{host}:{port} closed the connection mid-response: {output}")
                _, kind, _, length, padding = struct.unpack("!BBHHBx", header)
                output[kind] += stream.read(length + padding)[:length]

    headers, _, body = output[STDOUT].partition(b"\r\n\r\n")
    if b"Status:" in headers or output[STDERR]:
        raise RuntimeError(f"{script} failed on {host}:{port}: {output}")
    return body.decode()
