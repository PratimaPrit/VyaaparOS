"""Optional Gemini planning. Agent tools can propose intent but cannot dispatch actions."""

import json
import os

from .intent import Intent


def make_agent():
    from google.adk.agents import Agent
    from google.adk.tools.agent_tool import AgentTool

    model = os.environ["PLANNER_MODEL"]
    roles = {
        "inventory": "Identify catalog SKU, pack size, quantity and buy versus target-stock intent.",
        "procurement": "Extract the INR spending cap in integer paise and the local delivery deadline.",
        "finance": "Identify whether the requester wants to follow up on overdue invoices.",
        "messaging": "Determine whether drafting customer reminders is part of this request.",
    }
    specialists = [
        AgentTool(agent=Agent(name=n, model=model, description=task, instruction=task))
        for n, task in roles.items()
    ]
    return Agent(
        name="vyapaar_planner",
        model=model,
        tools=specialists,
        instruction="Interpret the shop request in English, Hindi or Hinglish. Consult the relevant specialists. "
        "Use only the supplied catalog. Leave ambiguous fields null. Integer budget is in paise. "
        "Return only a JSON object matching this schema. Never claim an order or reminder was sent. "
        + json.dumps(Intent.model_json_schema()),
    )


async def plan(text, catalog, today, actor):
    from vertexai.agent_engines import AdkApp

    message = json.dumps(
        {"request": text, "catalog": catalog, "shop_date": today.isoformat()},
        ensure_ascii=False,
    )
    engine = os.getenv("AGENT_ENGINE_RESOURCE")
    if engine:
        import vertexai

        client = vertexai.Client(
            project=os.environ["GOOGLE_CLOUD_PROJECT"],
            location=os.environ["GOOGLE_CLOUD_LOCATION"],
        )
        app = client.agent_engines.get(name=engine)
    else:
        app = AdkApp(agent=make_agent())
    answer = ""
    async for event in app.async_stream_query(user_id=actor, message=message):
        if not isinstance(event, dict):
            event = event.model_dump(exclude_none=True)
        if event.get("author") != "vyapaar_planner":
            continue
        for part in event.get("content", {}).get("parts", []):
            if part.get("text") and not part.get("thought"):
                answer = part["text"]
    answer = answer.strip()
    if answer.startswith("```"):
        answer = answer.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    return Intent.model_validate_json(answer)
