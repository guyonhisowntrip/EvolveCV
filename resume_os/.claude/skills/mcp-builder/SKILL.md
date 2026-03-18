---
name: mcp-builder
description: Use this skill when the user asks to build an MCP server, add MCP tools to the Resume OS backend, expose resume agents as MCP tools, mentions "Model Context Protocol", "MCP server", "tool server", or wants to make the Resume OS agents callable from Claude directly via MCP.
version: 1.0.0
---

# MCP Server Builder — Resume OS

This skill guides building a local MCP (Model Context Protocol) server that exposes Resume OS agents as callable tools. This lets Claude invoke agents like `capture_update`, `run_ats_optimizer`, or `evaluate_persona` directly as MCP tools.

## Library

Use the `mcp` Python SDK (add to `backend/requirements.txt` as `mcp`).

```python
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp import types
```

## Standard MCP Server Pattern for Resume OS

```python
# backend/mcp_server.py
import asyncio
import json
from pathlib import Path
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp import types

app = Server("resume-os")

def load_prompt(name: str) -> str:
    return Path(f"prompts/{name}").read_text()

@app.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="capture_update",
            description="Capture a raw work update and run it through the question agent pipeline.",
            inputSchema={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Raw work update from the user"}
                },
                "required": ["text"]
            }
        ),
        types.Tool(
            name="run_ats_optimizer",
            description="Optimize resume bullets against a job description for ATS keyword match.",
            inputSchema={
                "type": "object",
                "properties": {
                    "bullets": {"type": "array", "items": {"type": "string"}},
                    "job_description": {"type": "string"}
                },
                "required": ["bullets", "job_description"]
            }
        ),
        types.Tool(
            name="evaluate_persona",
            description="Evaluate resume content through recruiter, hiring_manager, or ats_system persona.",
            inputSchema={
                "type": "object",
                "properties": {
                    "persona": {"type": "string", "enum": ["recruiter", "hiring_manager", "ats_system"]},
                    "resume_content": {"type": "string"}
                },
                "required": ["persona", "resume_content"]
            }
        ),
    ]

@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    if name == "capture_update":
        # Run update_question_agent
        prompt = load_prompt("update_question_agent.txt").replace("{{raw_update}}", arguments["text"])
        result = {"questions": prompt}  # Replace with actual Anthropic SDK call
        return [types.TextContent(type="text", text=json.dumps(result))]

    if name == "evaluate_persona":
        persona_file = f"personas/{arguments['persona']}_persona.md"
        if not Path(persona_file).exists():
            persona_file = f"personas/{arguments['persona']}.md"
        persona_def = Path(persona_file).read_text()
        prompt = (load_prompt("persona_evaluator_agent.txt")
                  .replace("{{persona_definition}}", persona_def)
                  .replace("{{resume_content}}", arguments["resume_content"]))
        result = {"prompt_ready": True}  # Replace with actual Anthropic SDK call
        return [types.TextContent(type="text", text=json.dumps(result))]

    return [types.TextContent(type="text", text=f"Unknown tool: {name}")]

async def main():
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())

if __name__ == "__main__":
    asyncio.run(main())
```

## Registering with Claude Code

Add to your project's `.claude/settings.json` (or `~/.claude/settings.json`):

```json
{
  "mcpServers": {
    "resume-os": {
      "command": "python",
      "args": ["backend/mcp_server.py"],
      "cwd": "/path/to/resume_os"
    }
  }
}
```

## Tool Naming Convention

| MCP tool name | Agent it wraps | Output file |
|---|---|---|
| `capture_update` | update_question_agent | updates/raw_updates.json |
| `classify_update` | resume_classifier_agent | updates/structured_updates.json |
| `write_bullet` | resume_writer_agent | resume_memory/achievements.json |
| `run_ats_optimizer` | ats_optimizer_agent | scorecards/ |
| `evaluate_persona` | persona_evaluator_agent | scorecards/ |
| `extract_github` | github_extractor_agent | resume_memory/projects.json |
| `extract_reference` | reference_extractor_agent | resume_memory/reference_patterns.json |

## Rules

- Every tool handler must write its output to the designated JSON file (Rule 2 from CLAUDE.md) before returning the MCP response
- Every tool handler must load its prompt from `/prompts/` at runtime (Rule 1 from CLAUDE.md)
- Keep `mcp_server.py` in `backend/` alongside `main.py`
