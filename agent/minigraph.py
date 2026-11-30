"""agent/minigraph.py - a tiny local stand-in for LangGraph's StateGraph.

Why it exists: LangGraph could not be installed in the environment where this
project was built (no package-install access). graph.py imports the real
LangGraph when available and falls back to this file otherwise. The API
(add_node / add_edge / add_conditional_edges / set_entry_point / compile /
invoke) matches LangGraph, so switching engines needs no code change.
"""
from typing import Callable, Dict, Optional

END = "__end__"


class StateGraph:
    def __init__(self, state_schema=None):
        self.nodes: Dict[str, Callable] = {}
        self.edges: Dict[str, str] = {}
        self.conditional: Dict[str, tuple] = {}
        self.entry: Optional[str] = None

    def add_node(self, name: str, fn: Callable) -> None:
        self.nodes[name] = fn

    def add_edge(self, src: str, dst: str) -> None:
        self.edges[src] = dst

    def add_conditional_edges(self, src: str, router: Callable, path_map: Optional[dict] = None) -> None:
        self.conditional[src] = (router, path_map)

    def set_entry_point(self, name: str) -> None:
        self.entry = name

    def compile(self) -> "CompiledGraph":
        if not self.entry:
            raise ValueError("entry point not set")
        return CompiledGraph(self)


class CompiledGraph:
    def __init__(self, graph: StateGraph):
        self.g = graph
        self.trace = []  # list of visited node names (handy for tests)

    def invoke(self, state: dict) -> dict:
        current, steps = self.g.entry, 0
        self.trace = []
        while current != END:
            steps += 1
            if steps > 50:
                raise RuntimeError("graph loop detected")
            self.trace.append(current)
            update = self.g.nodes[current](state) or {}
            state = {**state, **update}          # merge partial update into shared state
            if current in self.g.conditional:
                router, path_map = self.g.conditional[current]
                key = router(state)
                current = path_map[key] if path_map else key
            else:
                current = self.g.edges.get(current, END)
        return state
