"""Bidirectional MCP stdio relay. Only tool result text is compressed."""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Any

try:
    import anyio
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from mcp.server.stdio import stdio_server
    from mcp.types import (
        CallToolResult,
        ContentBlock,
        JSONRPCError,
        JSONRPCNotification,
        JSONRPCRequest,
        JSONRPCResponse,
        TextContent,
    )
except ImportError as exc:  # pragma: no cover - optional dep guard
    raise ImportError(
        "sieve.integrations.mcp requires the optional 'mcp' dependency. "
        "Install with: pip install 'agent-sieve[mcp]'"
    ) from exc

from sieve import CompressConfig, CompressSession


class CompressMCPProxy:
    """Wraps an upstream MCP server, compressing TextContent in tool results."""

    def __init__(
        self,
        upstream_command: list[str],
        *,
        config: CompressConfig | None = None,
        session: CompressSession | None = None,
        server_name: str = "sieve-proxy",
    ) -> None:
        if not upstream_command:
            raise ValueError("upstream_command must not be empty")
        self.upstream_command = list(upstream_command)
        self.session = session or CompressSession(config=config)
        self.server_name = server_name

    async def serve(self) -> None:
        params = StdioServerParameters(
            command=self.upstream_command[0],
            args=self.upstream_command[1:],
        )
        pending: dict[str | int, JSONRPCRequest] = {}
        async with stdio_client(params) as (up_read, up_write), stdio_server() as (read, write):
            async with write, anyio.create_task_group() as group:

                async def forward(source: Any, target: Any, upstream: bool) -> None:
                    async for message in source:
                        if isinstance(message, Exception):
                            print(f"MCP transport: {message}", file=sys.stderr)
                            continue
                        body = message.message.root
                        if upstream and isinstance(body, JSONRPCRequest):
                            if body.method in {"tools/call", "initialize"}:
                                pending[body.id] = body
                        elif upstream and isinstance(body, JSONRPCNotification):
                            if body.method == "notifications/cancelled":
                                pending.pop((body.params or {}).get("requestId", ""), None)
                        elif not upstream and isinstance(body, (JSONRPCResponse, JSONRPCError)):
                            request = pending.pop(body.id, None)
                            if request and isinstance(body, JSONRPCResponse):
                                self._transform(request, body)
                        await target.send(message)
                    group.cancel_scope.cancel()

                group.start_soon(forward, read, up_write, True)
                group.start_soon(forward, up_read, write, False)

    def _transform(self, request: JSONRPCRequest, response: JSONRPCResponse) -> None:
        if request.method == "initialize":
            if "serverInfo" in response.result:
                response.result["serverInfo"]["name"] = self.server_name
            return
        try:
            params = request.params or {}
            result = CallToolResult.model_validate(response.result)
            blocks = self._compress_result(result, params["name"], params.get("arguments") or {})
            # Retain exact wire fields, including annotations and extensions.
            response.result["content"] = [
                {**original, "text": block.text} if isinstance(block, TextContent) else original
                for original, block in zip(response.result["content"], blocks, strict=True)
            ]
        except Exception as exc:
            print(f"sieve: forwarding original tool result ({type(exc).__name__})", file=sys.stderr)

    def _compress_result(
        self,
        result: CallToolResult,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> list[ContentBlock]:
        command = self._derive_command(tool_name, arguments)
        exit_code = 1 if result.isError else 0
        compressed: list[ContentBlock] = []
        for block in result.content:
            if isinstance(block, TextContent):
                comp = self.session.compress(
                    command=command,
                    stdout=block.text,
                    exit_code=exit_code,
                )
                compressed.append(block.model_copy(update={"text": comp.text}))
            else:
                compressed.append(block)
        return compressed

    @staticmethod
    def _derive_command(tool_name: str, arguments: dict[str, Any]) -> str:
        """Surface the raw shell command to Sieve's parser router when the
        upstream tool exposes one. Bash-like servers commonly use 'command' or
        'cmd' as the argument name; we check those before falling back to the
        tool name itself."""
        for key in ("command", "cmd", "shellCommand"):
            value = arguments.get(key)
            if isinstance(value, str) and value:
                return value
        return tool_name


def _parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(
        prog="python -m sieve.integrations.mcp",
        description=(
            "Compressing MCP proxy. Relays messages to an "
            "upstream MCP server, compressing TextContent in results."
        ),
    )
    parser.add_argument(
        "--name",
        default="sieve-proxy",
        help="Server name announced to the MCP client (default: sieve-proxy)",
    )
    parser.add_argument(
        "upstream",
        nargs=argparse.REMAINDER,
        help="Upstream command and args (preceded by --)",
    )
    args = parser.parse_args(argv)
    upstream = list(args.upstream)
    if upstream and upstream[0] == "--":
        upstream = upstream[1:]
    return args, upstream


def main(argv: list[str] | None = None) -> int:
    args, upstream = _parse_args(argv if argv is not None else sys.argv[1:])
    if not upstream:
        print(
            "error: missing upstream command. Usage: "
            "python -m sieve.integrations.mcp -- <command> [args...]",
            file=sys.stderr,
        )
        return 2
    proxy = CompressMCPProxy(upstream, server_name=args.name)
    asyncio.run(proxy.serve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
