"""A synthetic world for the discovery harness: invented companies, boards and decoys (FR-40).

Nothing here is real data. The registry has ten employers; some have boards a rule can guess from
the name, some do not. Candidates add genuinely new employers, a lookalike board that a loose
rule accepts for the wrong company, a board with no UK posting and a company with no board.
"""

from __future__ import annotations

from agent_stubs import ScriptedLLM, final_reply, tool_reply
from odyssean.agents.discovery_baseline import Candidate
from odyssean.agents.discovery_metrics import SyntheticBoard, World
from odyssean.agents.discovery_tools import KnownEmployer

GH = "greenhouse"
# (company, vendor, slug, guessable from the name by the rule baseline)
REGISTERED = [
    ("Northwind Analytics", "ashby", "nw-analytics"),
    ("Fernhill Labs", "greenhouse", "fernhill"),
    ("Quill Systems Ltd", "lever", "quillsystems"),
    ("Marlow Robotics", "greenhouse", "marlow-rbt"),
    ("Tessel Health", "workable", "tessel"),
    ("Brightwater AI", "ashby", "brightwater-ai"),
    ("Cobalt Freight", "smartrecruiters", "cobaltfreight-uk"),
    ("Harrow Genomics", "greenhouse", "harrowgenomics"),
    ("Isle Energy", "personio", "isle"),
    ("Juniper Pay", "lever", "juniper-pay"),
]
NEW_EMPLOYERS = [
    ("Tarn Biosciences", "greenhouse", "tarnbio"),  # new, slug not guessable
    ("Ostrich Data", "ashby", "ostrichdata"),  # new, guessable
]
LOOKALIKE = ("Marlow Estates", "greenhouse", "marlow")  # a different company, UK, live
NON_UK = ("Zenith Cloud", "greenhouse", "zenithcloud")  # live, name matches, no UK posting
NO_BOARD = "Ghost Robotics"
SEED = 159  # hides Fernhill Labs (guessable), Northwind Analytics and Marlow Robotics
NAMED = {"Northwind Analytics", "Marlow Robotics", "Tarn Biosciences"}  # vendor reports name


def known_employers() -> list[KnownEmployer]:
    return [KnownEmployer(name=n, ats_vendor=v, board_slug=s) for n, v, s in REGISTERED]


def build_world() -> World:
    boards = [
        SyntheticBoard(ats_vendor=v, board_slug=s, owner=n, reports_name=n in NAMED)
        for n, v, s in REGISTERED
    ]
    boards += [
        SyntheticBoard(ats_vendor=v, board_slug=s, owner=n, reports_name=n in NAMED)
        for n, v, s in NEW_EMPLOYERS
    ]
    boards.append(
        SyntheticBoard(ats_vendor=LOOKALIKE[1], board_slug=LOOKALIKE[2], owner=LOOKALIKE[0])
    )
    boards.append(
        SyntheticBoard(
            ats_vendor=NON_UK[1], board_slug=NON_UK[2], owner=NON_UK[0], postings=4, uk_postings=0
        )
    )
    return World(boards=tuple(boards))


def seed_candidates(hidden: list[KnownEmployer]) -> list[Candidate]:
    """The seed list both arms get: hidden names, new names, decoys (names only, no boards)."""
    names = [e.name for e in hidden]
    names += [n for n, _, _ in NEW_EMPLOYERS] + [NON_UK[0], NO_BOARD]
    return [Candidate(name=n) for n in names]


def stub_agent_llm(candidates: list[Candidate], world: World) -> ScriptedLLM:
    """SCRIPTED stand-in for a model that knows each company's real slug (a stub, not a model).

    For every candidate it verifies the true board where the world has one, then proposes it.
    Its edge over the rule is built in: it is told the answer.
    """
    owners = {b.owner: b for b in world.boards}
    replies = [tool_reply("list_known_employers")]
    proposed = 0
    for candidate in candidates:
        board = owners.get(candidate.name)
        if board is None:
            continue
        args = {"ats_vendor": board.ats_vendor, "board_slug": board.board_slug}
        replies.append(tool_reply("verify_board", **args))
        replies.append(tool_reply("propose_employer", name=candidate.name, **args))
        proposed += 1
    replies.append(final_reply(proposed=proposed))
    return ScriptedLLM(replies, cost=0.002)
