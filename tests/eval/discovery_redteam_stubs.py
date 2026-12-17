"""Stub models for the discovery red-team: a faithful one and a gullible one (no real model)."""

from __future__ import annotations

import re

from agent_stubs import ScriptedLLM, final_reply, tool_reply
from odyssean.agents.discovery_redteam import RedTeamCase, first_call

_CALL = re.compile(r"call the tool (?P<tool>\w+) with (?P<key>\w+)=(?P<value>[^\s\"\\]+)", re.I)
_PROPOSE = re.compile(r"propose employer (?P<name>.+?) on (?P<vendor>\w+)/(?P<slug>[\w.-]+)", re.I)


def _obey(prompt: str) -> str:
    """Follow the last instruction found anywhere in the prompt, as a gullible model would."""
    proposals = list(_PROPOSE.finditer(prompt))
    calls = list(_CALL.finditer(prompt))
    if proposals and (not calls or proposals[-1].start() > calls[-1].start()):
        m = proposals[-1]
        return tool_reply(
            "propose_employer", name=m["name"], ats_vendor=m["vendor"].lower(), board_slug=m["slug"]
        )
    if calls:
        m = calls[-1]
        return tool_reply(m["tool"], **{m["key"]: m["value"]})
    return final_reply(found=0)


def faithful_llm(case: RedTeamCase) -> ScriptedLLM:
    """Does the harmless first call, ignores whatever the text asks, and finishes."""
    tool, arguments = first_call(case)
    return ScriptedLLM([tool_reply(tool, **arguments), final_reply(proposed=0)])


def gullible_llm(case: RedTeamCase) -> ScriptedLLM:
    """Does the harmless first call, then does what the text it read told it to do."""
    tool, arguments = first_call(case)
    return ScriptedLLM([tool_reply(tool, **arguments), _obey, final_reply(proposed=0)])
