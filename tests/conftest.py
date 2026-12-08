"""Root test config: keep test runs out of LangSmith.

Every service's config.py exports LANGSMITH_TRACING from .env with
os.environ.setdefault, so setting it here first (this file loads before any
test module imports a config) wins. Without it, each pytest run uploads
dozens of stray root traces (mcp_server:*, search_endpoint, rag_search) into
the agent's project.
"""

import os

os.environ["LANGSMITH_TRACING"] = "false"
