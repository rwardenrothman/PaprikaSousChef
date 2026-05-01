import asyncio
import json
import os
import sys
import logging
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Configure logging to stderr
logging.basicConfig(level=logging.INFO, stream=sys.stderr)
logger = logging.getLogger("test-mcp-client")

async def run():
    # Define server parameters
    # We use 'uv' here as it's likely available, but 'poetry' works too if configured
    # Adjust the command to match what works for you in the terminal
    # If 'poetry run paprika-mcp' works, use that.
    
    # Using 'uv' with 'mcp' dependency to run the script directly is robust
    server_params = StdioServerParameters(
        command="uv",
        args=["run", "--with", "mcp", "paprika_sous_chef/server.py"],
        env={
            "PAPRIKA_DB_PATH": os.environ.get("PAPRIKA_DB_PATH", r"%LocalAppData%\Paprika Recipe Manager 3\Database\Paprika.sqlite"),
            "ENABLE_VECTOR_SEARCH": "false" # Keep it simple
        }
    )

    logger.info(f"Starting server with command: {server_params.command} {' '.join(server_params.args)}")

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            # Initialize the connection
            await session.initialize()
            logger.info("\n--- Server Initialized ---")

            # List tools
            tools = await session.list_tools()
            logger.info(f"\n--- Available Tools ({len(tools.tools)}) ---")
            for tool in tools.tools:
                logger.info(f" - {tool.name}: {tool.description}")

            # List resources
            resources = await session.list_resources()
            logger.info(f"\n--- Available Resources ({len(resources.resources)}) ---")
            for resource in resources.resources:
                logger.info(f" - {resource.name} ({resource.uri})")

            # Try to call a tool (e.g., search_recipes)
            logger.info("\n--- Testing Tool: search_recipes ---")
            try:
                result = await session.call_tool("search_recipes", arguments={"query": "chicken", "limit": 1})
                logger.info("Result:")
                # The result is a list of content blocks
                for content in result.content:
                    if content.type == "text":
                        logger.info(content.text)
            except Exception as e:
                logger.error(f"Tool call failed: {e}")

if __name__ == "__main__":
    # Ensure we are in the project root
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    asyncio.run(run())
