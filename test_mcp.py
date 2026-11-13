"""Kiểm tra MCP luat-vn qua giao thức MCP thật (stdio). Chạy: .venv\Scripts\python test_mcp.py"""
import asyncio
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent
CASES = [
    ("search_laws", {"tu_khoa": "luật hợp tác xã", "loai": "Luật", "gioi_han": 3}, "17/2023/QH15"),
    ("get_law", {"ma": "17/2023/QH15", "dieu": "5"}, "Điều 5."),
    ("law_status", {"ma": "17/2023/QH15", "ngay": "2026-11-14"}, "CÓ hiệu lực"),
    ("law_changes", {"tu_ngay": "2026-10-01", "tu_khoa": "thuế"}, "hiệu lực"),
]


async def main():
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")])
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = {t.name for t in (await s.list_tools()).tools}
        assert tools == {c[0] for c in CASES}, f"thiếu công cụ: {tools}"
        failed = 0
        for name, args, expect in CASES:
            res = await s.call_tool(name, args)
            text = "".join(getattr(c, "text", "") for c in res.content)
            ok = not res.is_error and expect in text
            failed += not ok
            print(f"{'ĐẠT' if ok else 'LỖI'}  {name}: {text[:110].replace(chr(10), ' ')}")
        print("TẤT CẢ ĐẠT" if not failed else f"{failed} CÔNG CỤ LỖI")
        return failed


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(1 if asyncio.run(main()) else 0)
