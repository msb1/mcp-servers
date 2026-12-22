"""Write agent-provided Lean sources into the shared Physlib scratch folder."""

import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from pydantic import BaseModel, Field

PROJECT_ROOT = Path("/workspace/physlib")


class ScratchFile(BaseModel):
    file_path: str = Field(description="Path relative to the Lean project root.")


def write_scratch(
    filename: Annotated[
        str,
        Field(
            description="A plain .lean filename, such as Smoke.lean.",
            pattern=r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,119}\.lean$",
        ),
    ],
    content: Annotated[
        str, Field(description="Complete UTF-8 Lean source.", max_length=262_144)
    ],
) -> ScratchFile:
    """Create or replace a file in Scratch for use with Lean LSP tools."""
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,119}\.lean", filename):
        raise ToolError("Pass a plain .lean filename.")
    if not (PROJECT_ROOT / ".git").is_dir():
        raise ToolError("The Physlib checkout is still initializing.")

    scratch = PROJECT_ROOT / "Scratch"
    scratch.mkdir(exist_ok=True)
    if scratch.resolve() != PROJECT_ROOT.resolve() / "Scratch":
        raise ToolError("Scratch must be a directory inside the Physlib checkout.")

    destination = scratch / filename
    draft = NamedTemporaryFile(mode="w", encoding="utf-8", dir=scratch, delete=False)
    temporary_path = Path(draft.name)
    try:
        with draft:
            draft.write(content)
        temporary_path.replace(destination)
    finally:
        temporary_path.unlink(missing_ok=True)

    return ScratchFile(file_path=f"Scratch/{filename}")


def main() -> None:
    token = os.environ.get("LEAN_SCRATCH_MCP_TOKEN", "").strip()
    if not token:
        raise SystemExit("Set LEAN_SCRATCH_MCP_TOKEN to start the scratch writer.")

    auth = StaticTokenVerifier(tokens={token: {"client_id": "lean-scratch"}})
    server = FastMCP("lean-scratch-mcp", auth=auth)
    server.tool(name="lean_write_scratch")(write_scratch)
    server.run(transport="http", host="0.0.0.0", port=9083)


if __name__ == "__main__":
    main()
