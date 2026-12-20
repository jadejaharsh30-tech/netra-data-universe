"""Client for MOSPI's official eSankhyiki MCP server (https://mcp.mospi.gov.in): JSON-RPC over HTTP, no login.
Workflow per MOSPI: list_datasets -> get_indicators -> get_metadata -> get_data (all filters inside `filters`)."""
import json, time

URL = "https://mcp.mospi.gov.in/"
QUERY = "netra-data-universe India Macro agent (public research site): routine monthly refresh of headline series"


class Mospi:
    def __init__(self, s):
        self.s, self.sid, self.n = s, None, 0
        self._rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "netra-data-universe", "version": "1"}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _post(self, body):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        r = self.s.post(URL, json=body, headers=h, timeout=120)
        self.sid = r.headers.get("Mcp-Session-Id", self.sid)
        return r

    def _rpc(self, method, params):
        self.n += 1
        for wait in (0, 5, 20):
            time.sleep(wait + 0.3)
            try:
                r = self._post({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
                txt = r.text
                if "text/event-stream" in r.headers.get("content-type", ""):
                    datas = [l[5:].strip() for l in txt.splitlines() if l.startswith("data:")]
                    txt = datas[-1] if datas else "{}"
                res = json.loads(txt)
                if "error" not in res:
                    return res
            except Exception:
                pass
        raise RuntimeError(f"MOSPI MCP did not answer {method}")

    def tool(self, name, args):
        res = self._rpc("tools/call", {"name": name, "arguments": {**args, "user_query": QUERY}})
        txt = "".join(p.get("text", "") for p in res.get("result", {}).get("content", []) if p.get("type") == "text")
        try:
            return json.loads(txt)
        except Exception:
            try:   # some replies are Python-literal dicts
                import ast
                return ast.literal_eval(txt)
            except Exception:
                return {"raw": txt}

    def metadata(self, dataset, **kw):
        return self.tool("get_metadata", {"dataset": dataset, **kw})

    def rows(self, dataset, filters, page_size=100, max_pages=80):   # MOSPI rejects limits much above 100
        """All rows for a filter set, following MOSPI's pagination. Raises with MOSPI's hint on invalid filters."""
        out, page = [], 1
        while page <= max_pages:
            r = self.tool("get_data", {"dataset": dataset, "filters": {**filters, "limit": str(page_size), "page": str(page)}})
            if isinstance(r, dict) and r.get("error"):
                raise RuntimeError(f"MOSPI {dataset} {filters}: {r.get('error')} {r.get('hint', '')}".strip())
            d = r.get("data") if isinstance(r, dict) else None
            if isinstance(d, dict):
                d = next((v for v in d.values() if isinstance(v, list)), [])
            if not d:
                break
            out += d
            meta = r.get("meta_data") or {}
            if isinstance(meta, str):
                try:
                    import ast
                    meta = ast.literal_eval(meta)
                except Exception:
                    meta = {}
            if page >= int(meta.get("totalPages") or 1):
                break
            page += 1
        return out
