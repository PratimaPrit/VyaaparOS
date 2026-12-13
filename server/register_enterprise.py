"""Register the deployed Agent Engine planner as an agent in a Gemini Enterprise app.

Run after ``python -m server.deploy_agent``:

    GOOGLE_CLOUD_PROJECT=my-project \\
    GEMINI_ENTERPRISE_APP_ID=my-app \\
    AGENT_ENGINE_RESOURCE=projects/my-project/locations/us-central1/reasoningEngines/123 \\
    python -m server.register_enterprise

``GEMINI_ENTERPRISE_LOCATION`` selects the app's multi-region (``global`` by default,
or ``us``/``eu``). Credentials come from Application Default Credentials; the caller
needs the Gemini Enterprise Admin role. Re-running is safe: an agent that already
points at the same reasoning engine is reported instead of duplicated.

API: Discovery Engine v1alpha ``engines.assistants.agents.create`` with
``adkAgentDefinition.provisionedReasoningEngine``, as documented at
https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent
and https://docs.cloud.google.com/gemini/enterprise/docs/reference/rest/v1alpha/projects.locations.collections.engines.assistants.agents
"""

import argparse
import os
import re

SCOPE = "https://www.googleapis.com/auth/cloud-platform"
ENGINE = re.compile(r"projects/[^/]+/locations/[^/]+/reasoningEngines/[^/]+")
DISPLAY_NAME = "VyapaarOS procurement planner"
DESCRIPTION = (
    "Plans supplier purchase orders and overdue-payment reminders for a kirana shop "
    "from English, Hindi or Hinglish requests. It only proposes plans; the shop owner "
    "approves and executes them in VyapaarOS."
)


def agents_url(project, location, app_id):
    return (
        f"https://{location}-discoveryengine.googleapis.com/v1alpha/projects/{project}"
        f"/locations/{location}/collections/default_collection/engines/{app_id}"
        "/assistants/default_assistant/agents"
    )


def existing(session, url, engine):
    params = {}
    while True:
        response = session.get(url, params=params)
        response.raise_for_status()
        body = response.json()
        for agent in body.get("agents", []):
            definition = agent.get("adkAgentDefinition", {})
            if definition.get("provisionedReasoningEngine", {}).get("reasoningEngine") == engine:
                return agent["name"]
        if not body.get("nextPageToken"):
            return None
        params = {"pageToken": body["nextPageToken"]}


def register(session, project, location, app_id, engine, display_name, description):
    """Create the agent unless one already uses ``engine``. Returns the agent resource name."""
    if not ENGINE.fullmatch(engine):
        raise SystemExit(
            "AGENT_ENGINE_RESOURCE must look like "
            "projects/PROJECT/locations/LOCATION/reasoningEngines/ID "
            "(printed by python -m server.deploy_agent)."
        )
    url = agents_url(project, location, app_id)
    name = existing(session, url, engine)
    if name:
        return name
    response = session.post(
        url,
        json={
            "displayName": display_name,
            "description": description,
            "adkAgentDefinition": {
                "provisionedReasoningEngine": {"reasoningEngine": engine}
            },
        },
    )
    response.raise_for_status()
    return response.json()["name"]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--display-name", default=DISPLAY_NAME)
    parser.add_argument("--description", default=DESCRIPTION)
    args = parser.parse_args()
    required = ("GOOGLE_CLOUD_PROJECT", "GEMINI_ENTERPRISE_APP_ID", "AGENT_ENGINE_RESOURCE")
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        raise SystemExit(f"Set {', '.join(missing)} before registering the agent.")

    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(scopes=[SCOPE])
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    session = AuthorizedSession(credentials)
    # Bill quota to the project when ADC holds user credentials.
    session.headers["X-Goog-User-Project"] = project
    print(
        register(
            session,
            project,
            os.getenv("GEMINI_ENTERPRISE_LOCATION", "global"),
            os.environ["GEMINI_ENTERPRISE_APP_ID"],
            os.environ["AGENT_ENGINE_RESOURCE"],
            args.display_name,
            args.description,
        )
    )


if __name__ == "__main__":
    main()
