from __future__ import annotations

import json
import sys
from typing import Any, BinaryIO

from .._version import __version__
from . import core

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]


def _read_message(stream: BinaryIO) -> tuple[dict[str, Any] | None, bool]:
    first = stream.readline()
    if not first:
        return None, False
    framed = first.lower().startswith(b"content-length:")
    if framed:
        length = int(first.split(b":", 1)[1].strip())
        while True:
            line = stream.readline()
            if line in {b"\r\n", b"\n", b""}:
                break
            if line.lower().startswith(b"content-length:"):
                length = int(line.split(b":", 1)[1].strip())
        raw = stream.read(length)
    else:
        raw = first
    if not raw.strip():
        return None, framed
    return json.loads(raw.decode("utf-8")), framed


def _write_message(
    stream: BinaryIO, payload: dict[str, Any], *, headers: bool = False
) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if headers:
        stream.write(f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw)
    else:
        stream.write(raw + b"\n")
    stream.flush()


def _result(req: dict[str, Any], result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req.get("id"), "result": result}


def _error_response(
    req: dict[str, Any], code: int, message: str, data: Any = None
) -> dict[str, Any]:
    err = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req.get("id"), "error": err}


def handle_request(
    req: dict[str, Any],
    *,
    repo: str,
    profile: str,
    agent_id: str = "",
) -> dict[str, Any] | None:
    method = str(req.get("method") or "")
    params = req.get("params") if isinstance(req.get("params"), dict) else {}
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return _result(req, {})
    if method == "initialize":
        requested_protocol = str(params.get("protocolVersion") or "")
        protocol_version = (
            requested_protocol
            if requested_protocol in SUPPORTED_PROTOCOL_VERSIONS
            else DEFAULT_PROTOCOL_VERSION
        )
        return _result(
            req,
            {
                "protocolVersion": protocol_version,
                "serverInfo": {"name": "aictx", "version": __version__},
                "capabilities": {"tools": {}},
            },
        )
    if profile in {"core", "team"}:
        specs = core.TOOLS
        if profile == "team":
            from .. import assist, team_cli

            specs = {**specs, "aictx_team": team_cli.TOOL, "aictx_assist": assist.TOOL}
        if method == "tools/list":
            return _result(req, {"tools": [{"name": k, **v} for k, v in specs.items()]})
        if method == "tools/call":
            arguments = params.get("arguments", {})
            if not isinstance(arguments, dict):
                return _error_response(req, -32602, "Invalid arguments")
            if profile == "team" and params.get("name") == "aictx_team":
                data = team_cli.call(repo, arguments, agent_id)
            elif profile == "team" and params.get("name") == "aictx_assist":
                if arguments.get("action") == "share" and agent_id:
                    if arguments.get("agent_id", agent_id) != agent_id:
                        return _error_response(
                            req, -32602, "Different configured agent"
                        )
                    arguments = dict(arguments, agent_id=agent_id)
                data = assist.call(repo, arguments)
            else:
                data = core.call(repo, str(params.get("name", "")), arguments, agent_id)
            return _result(
                req,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                data, ensure_ascii=False, separators=(",", ":")
                            ),
                        }
                    ],
                    "isError": "error" in data,
                },
            )
        if method in {"prompts/list", "resources/list"}:
            return _result(req, {method.split("/")[0]: []})
        if method in {"resources/read", "prompts/get"}:
            return _error_response(req, -32602, "Unavailable in core")
    return _error_response(req, -32601, f"Method not found: {method}")


def serve_stdio(
    *,
    repo: str = ".",
    profile: str = "core",
    agent_id: str = "",
) -> int:
    while True:
        framed = True
        try:
            req, framed = _read_message(sys.stdin.buffer)
        except (ValueError, OverflowError) as exc:
            _write_message(
                sys.stdout.buffer,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": str(exc)},
                },
                headers=True,
            )
            continue
        if req is None:
            return 0
        if not isinstance(req, dict):
            _write_message(
                sys.stdout.buffer,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "Invalid Request"},
                },
                headers=framed,
            )
            continue
        response = handle_request(req, repo=repo, profile=profile, agent_id=agent_id)
        if response is not None and "id" in req:
            _write_message(sys.stdout.buffer, response, headers=framed)


def register(sub):
    parser = sub.add_parser("mcp-server", help="Serve local tools over stdio")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--profile", choices=["core", "team"], default="core")
    parser.add_argument("--agent-id", default="")
    parser.set_defaults(
        func=lambda args: serve_stdio(
            repo=args.repo, profile=args.profile, agent_id=args.agent_id
        )
    )
