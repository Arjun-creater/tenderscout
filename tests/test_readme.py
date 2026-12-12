"""The README's bid-graph diagram must match the compiled graph.

The diagram is written by hand (with readable edge labels), so this test is
what stops it from silently drifting when a node or edge changes.
"""

import re
from pathlib import Path

from agents.bid_graph import build_bid_graph

README = Path(__file__).resolve().parents[1] / "README.md"
# "a --> b" or "a -. label .-> b"
EDGE = re.compile(r"^\s*(\w+)\s+(?:-->|-\.(?: [^.]+ )?\.->)\s+(\w+)\s*$")


def _readme_bid_graph_edges() -> set[tuple[str, str]]:
    text = README.read_text()
    section = text[text.index("## The bid-analysis graph") :]
    block = section[section.index("```mermaid") : section.index("```\n", 10)]
    return {(m[1], m[2]) for line in block.splitlines() if (m := EDGE.match(line))}


def test_readme_diagram_matches_the_compiled_bid_graph() -> None:
    compiled = {(e.source, e.target) for e in build_bid_graph().get_graph().edges}
    assert _readme_bid_graph_edges() == compiled
