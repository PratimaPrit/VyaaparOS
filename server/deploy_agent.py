"""Deploy the read-only Gemini planner, with its specialist tools, to the configured Vertex project."""

import os
from importlib.metadata import version
from pathlib import Path

import vertexai
from vertexai.agent_engines import AdkApp

from .agents import make_agent

ROOT = Path(__file__).resolve().parents[1]
# The pickled agent references server.agents tools and the server.intent schema;
# they are imported by package path on the remote engine.
PACKAGES = ["server/__init__.py", "server/agents.py", "server/intent.py"]

if __name__ == "__main__":
    # extra_packages are archived with their relative paths, so stage from the repo root.
    os.chdir(ROOT)
    client = vertexai.Client(
        project=os.environ["GOOGLE_CLOUD_PROJECT"],
        location=os.environ["GOOGLE_CLOUD_LOCATION"],
    )
    engine = client.agent_engines.create(
        agent=AdkApp(agent=make_agent()),
        config={
            "display_name": "VyapaarOS workflow planner",
            "staging_bucket": os.environ["STAGING_BUCKET"],
            # Match the versions that pickled the agent locally.
            "requirements": [
                f"google-cloud-aiplatform[agent_engines,adk]=={version('google-cloud-aiplatform')}",
                f"google-adk=={version('google-adk')}",
                f"pydantic=={version('pydantic')}",
            ],
            "extra_packages": PACKAGES,
        },
    )
    print(engine.api_resource.name)
