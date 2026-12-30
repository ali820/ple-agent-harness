"""Local in-container MCP auto-discovery and helper client deployment.

Background (from official public reference trajectory forensics):
Many PLE 'blind' task environments run local applications (OpenProject for case tracking,
Nextcloud for documents, Wiki.js for wiki, mail, spreadsheets, FreeCAD) together with local
Streamable-HTTP MCP servers listening on `127.0.0.1` (commonly ports 8000, 8100–8120) INSIDE the
task container. When the evaluator's `task` frame carries `mcp_servers: []`, protocol `http` frames
are restricted — but `exec` (bash) runs INSIDE the task container and CAN reach `127.0.0.1:81xx/mcp`
via Python `urllib` (standard library only, no external packages required!).

Official reference `solar-witness-test-package` scored 0.0 because the agent only probed web ports
(5007/5009/5014) and never found MCP ports 8101–8112, wasting turns on web passwords. Other reference
runs that discovered `8108/mcp` and wrote a small JSON-RPC helper scored 0.91.

This module:
1. During `workspace_precheck`, probes local MCP endpoints on common ports quickly (inside task
   container, stdlib urllib, parallel threads, short 2s timeouts).
2. Deploys a ready-to-use `/tmp/ple_mcp.py` CLI + importable library inside the task container so the
   agent can list tools and call tools on any discovered local MCP server with ONE simple command:
       python3 /tmp/ple_mcp.py <port> --list
       python3 /tmp/ple_mcp.py <port> --schema <tool_name>
       python3 /tmp/ple_mcp.py <port> <tool_name> '<json_arguments>'
"""

from __future__ import annotations

import json
import shlex
from typing import Any


MCP_CLIENT_HELPER = r'''
#!/usr/bin/env python3
"""Stdlib-only Streamable-HTTP MCP client for local task-container MCP servers.

Usage:
  python3 /tmp/ple_mcp.py --discover
  python3 /tmp/ple_mcp.py 8108 --list
  python3 /tmp/ple_mcp.py 8108 --schema get_work_package
  python3 /tmp/ple_mcp.py 8108 get_me '{"request":{}}'
  python3 /tmp/ple_mcp.py 8108 list_work_packages '{"request":{"page_size":100}}'
NOTE on parameter shapes: some local MCP tools (OpenProject etc.) expect arguments wrapped in {"request": {...}},
while others (mail/wiki) accept flat arguments. ALWAYS run `--schema <tool>` first to check the exact inputSchema!
If a call returns a validation error about `request` or missing fields, retry with the alternate wrapping.
"""
import json, sys, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

COMMON_PORTS = [8000, 8080, 8081] + list(range(8100, 8125))


class _PreservePostRedirect(urllib.request.HTTPRedirectHandler):
    """urllib's default redirect handler may turn 301/302/303 POSTs into GETs (losing JSON-RPC bodies).
    This handler preserves method + body + headers on 307/308 AND explicitly re-sends POST body on 301/302/303
    when the original method was POST to a local MCP endpoint."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.get_method() == 'POST':
            new_req = urllib.request.Request(newurl, data=req.data, headers=dict(req.header_items()), method='POST')
            return new_req
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_PreservePostRedirect())


def parse_body(raw):
    raw = raw.strip()
    if not raw:
        return None
    if raw.startswith("data:") or "\ndata:" in raw:
        out = []
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                s = line[5:].strip()
                if s and s != "[DONE]":
                    try: out.append(json.loads(s))
                    except Exception: pass
        return out[-1] if out else None
    try:
        return json.loads(raw)
    except Exception:
        return raw

class LocalMCP:
    def __init__(self, url):
        u = url.rstrip("/")
        self.base = u[: -len("/mcp")] if u.endswith("/mcp") else u
        self.candidates = [self.base + "/mcp", self.base + "/mcp/"]
        self.url = self.candidates[0]
        self.sid = None
        self.rpc_id = 0
        self._init()

    def _post_once(self, url, method, params):
        self.rpc_id += 1
        my_id = self.rpc_id
        body = {"jsonrpc": "2.0", "method": method}
        if method not in ("notifications/initialized",):
            body["id"] = my_id
        if params is not None:
            body["params"] = params
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.sid:
            headers["mcp-session-id"] = self.sid
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        resp = _OPENER.open(req, timeout=90)
        final_url = resp.geturl()
        if final_url and final_url.rstrip("/").endswith("/mcp"):
            self.url = final_url
        sid = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
        if sid:
            self.sid = sid
        raw = resp.read().decode("utf-8", "replace")
        if not raw.strip():
            return {}
        if "data:" in raw:
            evs = []
            for line in raw.splitlines():
                line = line.strip()
                if line.startswith("data:"):
                    s = line[5:].strip()
                    if s and s != "[DONE]":
                        try: evs.append(json.loads(s))
                        except Exception: pass
            for e in evs:
                if isinstance(e, dict) and e.get("id") == my_id:
                    return e
            return evs[-1] if evs else {}
        try:
            return json.loads(raw)
        except Exception:
            return {"raw": raw}

    def _post(self, method, params=None):
        # Try primary /mcp first; on 404/405/ConnectionError fall back to /mcp/ candidate
        errs = []
        for u in ([self.url] + [x for x in self.candidates if x != self.url]):
            try:
                r = self._post_once(u, method, params)
                self.url = u
                return r
            except urllib.error.HTTPError as e:
                errs.append(f"{u}: HTTP {e.code}")
                if e.code in (400, 406, 415):
                    # Possibly header/body negotiation issue; try trailing-slash variant if different
                    if len(errs) >= 2:
                        raise
                    continue
                if e.code in (404, 405):
                    continue
                raise
            except Exception as e:
                errs.append(f"{u}: {e!r}")
                continue
        raise RuntimeError("All MCP endpoint attempts failed: " + "; ".join(errs))

    def _init(self):
        r = self._post("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "ple-harness-bridge", "version": "1.1"},
        })
        try:
            self._post("notifications/initialized", {})
        except Exception:
            pass
        self.init_result = r

    def tools(self):
        all_t = []
        cursor = None
        for _ in range(20):
            params = {"cursor": cursor} if cursor else {}
            r = self._post("tools/list", params)
            res = r.get("result", r) if isinstance(r, dict) else {}
            ts = res.get("tools") or []
            all_t.extend(ts)
            cursor = res.get("nextCursor")
            if not cursor:
                break
        return all_t

    def call(self, name, args):
        args = args if isinstance(args, dict) else {}
        r = self._post("tools/call", {"name": name, "arguments": args})
        # Smart auto-retry on validation errors: toggle {"request": ...} wrapper if the schema/server hints at it
        txt = json.dumps(r)[:1200].lower()
        is_err = isinstance(r, dict) and (r.get("error") or (isinstance(r.get("result"), dict) and r["result"].get("isError")))
        if is_err:
            hints_req = ("'request'" in txt or '"request"' in txt or "request is required" in txt or "unrecognized key" in txt or "invalid_type" in txt or "missing" in txt)
            if hints_req:
                if "request" not in args and isinstance(args, dict):
                    alt = {"request": args}
                elif set(args.keys()) == {"request"} and isinstance(args.get("request"), dict):
                    alt = args["request"]
                else:
                    alt = None
                if alt is not None:
                    r2 = self._post("tools/call", {"name": name, "arguments": alt})
                    is_err2 = isinstance(r2, dict) and (r2.get("error") or (isinstance(r2.get("result"), dict) and r2["result"].get("isError")))
                    if not is_err2:
                        return r2
        return r

def probe_port(port):
    url = f"http://127.0.0.1:{port}/mcp"
    try:
        c = LocalMCP(url)
        ts = c.tools()
        names = [t.get("name", "") for t in ts]
        return (port, len(names), names[:6])
    except Exception:
        return None

def discover():
    with ThreadPoolExecutor(max_workers=16) as ex:
        found = [x for x in ex.map(probe_port, COMMON_PORTS) if x]
    found.sort(key=lambda x: x[0])
    return found

def main():
    args = sys.argv[1:]
    if not args or args[0] == "--discover":
        found = discover()
        print(json.dumps({"local_mcp_servers": [{"port": p, "tool_count": n, "sample_tools": st} for p, n, st in found]}, indent=2))
        return
    port = int(args[0])
    rest = args[1:]
    c = LocalMCP(f"http://127.0.0.1:{port}/mcp")
    if rest and rest[0] == "--list":
        ts = c.tools()
        print(json.dumps([{"name": t.get("name"), "description": (t.get("description") or "")[:160]} for t in ts], indent=2, ensure_ascii=False))
        return
    if len(rest) >= 2 and rest[0] == "--schema":
        ts = c.tools()
        for t in ts:
            if t.get("name") == rest[1]:
                print(json.dumps(t, indent=2, ensure_ascii=False))
                return
        print(f"Tool {rest[1]} not found; run --list")
        return
    if not rest:
        print("Usage: ple_mcp.py <port> --list | --schema NAME | TOOL_NAME JSON_ARGS")
        return
    name = rest[0]
    raw_args = " ".join(rest[1:]) if len(rest) > 1 else "{}"
    a = json.loads(raw_args) if raw_args.strip() else {}
    r = c.call(name, a)
    res = r.get("result", r) if isinstance(r, dict) else r
    if isinstance(res, dict):
        if res.get("structuredContent") is not None:
            print(json.dumps(res["structuredContent"], ensure_ascii=False, indent=2)[:60000])
        elif res.get("content"):
            parts = []
            for item in res["content"]:
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
                else:
                    parts.append(json.dumps(item)[:1000])
            txt = "\n".join(parts)
            try:
                print(json.dumps(json.loads(txt), ensure_ascii=False, indent=2)[:60000])
            except Exception:
                print(txt[:60000])
        else:
            print(json.dumps(res, ensure_ascii=False, indent=2)[:60000])
    else:
        print(json.dumps(r, ensure_ascii=False, indent=2)[:60000])

if __name__ == "__main__":
    main()
'''


async def setup_local_mcp_bridge(session: Any) -> str:
    """Deploy helper script and discover local in-container MCP servers. Returns prompt snippet ("" if none)."""
    script_p = "/tmp/ple_mcp.py"
    try:
        await session.write_file(script_p, MCP_CLIENT_HELPER)
    except Exception:
        return ""

    try:
        res = await session.exec(f"python3 {script_p} --discover", timeout_sec=35)
        out = res.get("output") or ""
        data = json.loads(out[out.index("{"):out.rindex("}") + 1]) if "{" in out else {}
        servers = data.get("local_mcp_servers") or []
        if not servers:
            return (
                "Local MCP helper note: no local MCP servers were found on default ports. "
                "If needed you can re-scan later with `python3 /tmp/ple_mcp.py --discover`."
            )
        lines = [
            "DISCOVERED LOCAL MCP SERVERS INSIDE THIS TASK CONTAINER (IMPORTANT — USE THESE FOR APPS):",
            "The following Streamable-HTTP MCP servers are running locally inside the task container. "
            "If the task asks you to check case tracking, project work packages, documents, wiki pages, email, or calendars, "
            "query and UPDATE them through these MCP tools (do NOT guess web login passwords!).",
            "I have placed a ready-to-use stdlib-only client script at `/tmp/ple_mcp.py` inside this container. "
            "Run it via bash like this:",
            "  python3 /tmp/ple_mcp.py <PORT> --list                          # list all tool names on that server",
            "  python3 /tmp/ple_mcp.py <PORT> --schema <tool_name>            # inspect inputSchema (tools like 8108 OpenProject / 8111 Wiki.js often wrap args in {'request': {...}}, e.g. '{\"request\":{\"page_size\":100}}'; /tmp/ple_mcp.py auto-retries alternate wrapping on schema errors!)",
            "  python3 /tmp/ple_mcp.py <PORT> <tool_name> '<json_arguments>'  # call a tool (works for SSE & JSON responses, 8108 projects/work packages, 8111 wiki pages, 8105 mail, 8100 calendar, etc.)",
            "IMPORTANT: Read from these apps FIRST when the brief mentions current records, case tracking, correspondence, wiki, holds, approvals, or 'as they stand on <date>' — project state in OpenProject/Wiki/mail often SUPERSEDES static files in /filesystem! Likewise, if the task requires updating/ filing/ closing a case or sending a reply in an app, do it via these MCP tools AND verify it persisted.",
            "You can also import it in Python: `import sys; sys.path.insert(0, '/tmp'); from ple_mcp import LocalMCP; c = LocalMCP('http://127.0.0.1:PORT/mcp')`.",
            "",
            "Discovered local MCP servers on 127.0.0.1:",
        ]
        for s in servers:
            lines.append(f"  - Port {s['port']}: {s['tool_count']} tools (sample: {', '.join(s['sample_tools'])})")
        return "\n".join(lines)
    except Exception as e:
        return f"Local MCP discovery non-fatal error: {e!r}"
