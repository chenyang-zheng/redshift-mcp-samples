"""Ask a question in plain language; a Strands agent decides which tools to call.

    uv run --group agents python examples/agents/strands_agent.py "华东 2026 年前三个月的工单量和 SLA 达成率？" --toolsets examples
    uv run --group agents python examples/agents/strands_agent.py "服务费用最高的 5 家客户是谁？" --toolsets examples --caller u_east
    uv run --group agents python examples/agents/strands_agent.py --toolsets explore      # no question: interactive

Two sets of AWS settings are involved, and they are independent:

  the MCP server   reads Redshift, configured by the REDSHIFT_MCP_* variables
  the agent        calls a model on Amazon Bedrock with the AWS SDK default
                   credentials; --model-id and --model-region pick the model

Strands supports other model providers too; swap BedrockModel for one of
them if Bedrock has no suitable model where you run.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from mcp import StdioServerParameters, stdio_client
from strands import Agent
from strands.models import BedrockModel
from strands.tools.mcp import MCPClient

ROOT = Path(__file__).resolve().parents[2]

ROLE = """\
You answer business questions with data from the tools you are given.
- Use only figures a tool returned. If no tool can answer, say so.
- When a tool fails, its message starts with a category; do what that category calls for.
- When a result carries as_of or notes, mention them in the answer.
- Answer in the language of the question.
"""


def connect(toolsets: str, caller: str | None, show_server_log: bool) -> MCPClient:
    """The MCP server as a Strands tool source, started the way any MCP client starts it.

    Which tools exist and on whose behalf they answer is fixed here, by the
    code that starts the server. The model only ever sees the resulting tools.
    """
    env = dict(os.environ, REDSHIFT_MCP_TOOLSETS=toolsets)
    env.pop("REDSHIFT_MCP_CALLER_ID", None)
    if caller:
        env["REDSHIFT_MCP_CALLER_ID"] = caller
    params = StdioServerParameters(command="uv", args=["run", "--directory", str(ROOT), "redshift-mcp-skeleton"], env=env)
    # The server writes one audit record per tool call to stderr.
    errlog = sys.stderr if show_server_log else open(os.devnull, "w")
    return MCPClient(lambda: stdio_client(params, errlog=errlog))


def build_agent(client: MCPClient, model_id: str | None, model_region: str | None) -> Agent:
    tools = client.list_tools_sync()
    print("tools the agent can call: " + ", ".join(tool.tool_name for tool in tools))
    settings = {"model_id": model_id, "region_name": model_region}
    model = BedrockModel(**{key: value for key, value in settings.items() if value})
    # The server's own instructions (how to use the tools, the rules of the
    # data) belong in the system prompt: Strands does not add them by itself.
    system_prompt = ROLE + "\n" + (client.server_instructions or "")
    return Agent(model=model, tools=tools, system_prompt=system_prompt, callback_handler=None)


def ask(agent: Agent, question: str) -> None:
    """Run one question to its answer, then show which tools the model called."""
    before = len(agent.messages)
    result = agent(question)
    for message in agent.messages[before:]:
        for block in message["content"]:
            if "toolUse" in block:
                use = block["toolUse"]
                print(f"  called  {use['name']} {json.dumps(use['input'], ensure_ascii=False)}")
            elif "toolResult" in block:
                got = block["toolResult"]
                text = " ".join(part.get("text", "") for part in got["content"])
                print(f"  {got.get('status', '?'):7} {' '.join(text.split())[:200]}")
    print(f"\n{str(result).strip()}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("question", nargs="?", help="omit to type questions interactively")
    parser.add_argument("--toolsets", default="explore", help="comma-separated toolsets to serve: explore, examples")
    parser.add_argument("--caller", help="user the server answers on behalf of (sets REDSHIFT_MCP_CALLER_ID)")
    parser.add_argument("--model-id", help="Bedrock model or inference profile id (default: the Strands default)")
    parser.add_argument("--model-region", help="AWS region of the model (default: the AWS SDK default)")
    parser.add_argument("--show-server-log", action="store_true", help="show the server's stderr, including audit records")
    args = parser.parse_args()

    # The server process lives as long as this block.
    with connect(args.toolsets, args.caller, args.show_server_log) as client:
        agent = build_agent(client, args.model_id, args.model_region)
        if args.question:
            ask(agent, args.question)
            return
        print("Type a question, or an empty line to quit.")
        while question := input("> ").strip():
            ask(agent, question)  # the agent keeps the conversation so far


if __name__ == "__main__":
    main()
