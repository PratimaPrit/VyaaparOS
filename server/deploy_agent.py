"""Deploy the read-only Gemini planner to the configured Vertex project."""

import os

import vertexai
from vertexai.agent_engines import AdkApp

from .agents import make_agent

if __name__ == "__main__":
    client = vertexai.Client(
        project=os.environ["GOOGLE_CLOUD_PROJECT"],
        location=os.environ["GOOGLE_CLOUD_LOCATION"],
    )
    engine = client.agent_engines.create(
        agent=AdkApp(agent=make_agent()),
        config={
            "display_name": "VyapaarOS workflow planner",
            "staging_bucket": os.environ["STAGING_BUCKET"],
            "requirements": [
                "google-cloud-aiplatform[agent_engines,adk]>=1.110,<2",
                "google-adk>=1.14,<3",
            ],
        },
    )
    print(engine.api_resource.name)
