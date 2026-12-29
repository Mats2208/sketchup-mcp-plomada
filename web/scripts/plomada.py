"""Llama una herramienta del MCP de Plomada en una instancia propia de SketchUp (puerto 7886).
   uv run --no-sync --project C:/mcp/plomada-mcp python scripts/mcp.py <tool> '<json>' [salida.json]"""
import asyncio, json, os, sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
RAIZ = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PLOMADA_PORT": "7886", "PLOMADA_HOME": str(RAIZ / "modelo/home"), "PLOMADA_TOOLS": "all"}

async def llamar(pedidos):
    p = StdioServerParameters(command="C:/mcp/plomada-mcp/.venv/Scripts/plomada-mcp.exe", args=[], env=ENV)
    out = []
    async with stdio_client(p) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        for tool, args in pedidos:
            res = await s.call_tool(tool, args)
            out.append("\n".join(c.text for c in res.content if c.type == "text"))
    return out

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    a = sys.argv[2] if len(sys.argv) > 2 else "{}"
    if a.startswith("@"): a = Path(a[1:]).read_text(encoding="utf-8")
    t = asyncio.run(llamar([(sys.argv[1], json.loads(a))]))[0]
    if len(sys.argv) > 3: Path(sys.argv[3]).write_text(t, encoding="utf-8")
    print(t)
