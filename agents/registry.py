"""Registry of the agents JARVIS can run."""

from agents.file_agent import FileAgent
from agents.location_agent import LocationAgent


AGENT_CLASSES = {
    "file": FileAgent,
    "location": LocationAgent,
}


def build_agents(manager=None):
    """Build one instance per registered agent."""

    return {
        name: agent_class(manager=manager)
        for name, agent_class in AGENT_CLASSES.items()
    }


def get_agent(name, manager=None):
    """Build one named agent, or raise KeyError when it is unknown."""

    try:
        agent_class = AGENT_CLASSES[name]
    except KeyError:
        raise KeyError(f"Unknown agent: {name}") from None

    return agent_class(manager=manager)