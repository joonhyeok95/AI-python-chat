"""그래프 조립 + 체크포인터 (승인 대기 중 상태 보존)."""

from __future__ import annotations

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from app.config import Settings
from app.graph.nodes import Deps, make_nodes
from app.graph.state import ChatState


def create_checkpointer(settings: Settings):
    if settings.checkpointer == "memory":
        return InMemorySaver(), None
    from langgraph.checkpoint.redis import RedisSaver

    cm = RedisSaver.from_conn_string(settings.redis_url.get_secret_value())
    saver = cm.__enter__()
    saver.setup()
    return saver, cm


def build_graph(deps: Deps, checkpointer):
    nodes = make_nodes(deps)
    g = StateGraph(ChatState)
    for name, fn in nodes.items():
        g.add_node(name, fn)
    g.add_edge(START, "load_context")
    g.add_edge("load_context", "rewrite")
    g.add_edge("retrieve", "assess")
    # 나머지 분기는 노드가 Command(goto=…) 로 정한다
    for terminal in ("chat_reply", "answer", "give_up"):
        g.add_edge(terminal, "persist")
    g.add_edge("persist", END)
    return g.compile(checkpointer=checkpointer)
