import hashlib
import json
from pathlib import Path
from typing import Any

HASH_FILE = Path(__file__).with_name("mcp_tool_hashes.json")


def hash_tool_definition(tool: Any) -> str:
    """Compute a deterministic SHA-256 hash of a tool's name, description, and schema."""
    payload = {
        "name": tool.name,
        "description": tool.description or "",
        "inputSchema": tool.input_schema,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def collect_tool_hashes(tools: list[Any]) -> dict[str, str]:
    """Return a sorted mapping of tool_name -> sha256 hex digest."""
    return {t.name: hash_tool_definition(t) for t in sorted(tools, key=lambda x: x.name)}