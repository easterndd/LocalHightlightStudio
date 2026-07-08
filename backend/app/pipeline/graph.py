"""
LangGraph 流水线构建器：定义各阶段节点和流转顺序。
v3.0: 移除 hook_copy 节点，narrative_naming 直连 clip_render。
"""
from __future__ import annotations

from langgraph.graph import END, StateGraph

from app.pipeline.nodes import (
    GraphState,
    clip_render_node,
    embed_store_node,
    ingest_node,
    llm_rank_node,
    narrative_naming_node,
    parallel_extract_node,
    scene_detect_node,
    score_node,
)


def build_video_graph():
    """构建完整的视频处理流水线图。"""
    graph = StateGraph(GraphState)

    # 添加节点
    graph.add_node("ingest", ingest_node)
    graph.add_node("scene_detect", scene_detect_node)
    graph.add_node("parallel_extract", parallel_extract_node)
    graph.add_node("embed_store", embed_store_node)
    graph.add_node("score", score_node)
    graph.add_node("llm_rank", llm_rank_node)
    graph.add_node("narrative_naming", narrative_naming_node)
    graph.add_node("clip_render", clip_render_node)

    # 设置入口
    graph.set_entry_point("ingest")

    # 顺序连接
    graph.add_edge("ingest", "scene_detect")
    graph.add_edge("scene_detect", "parallel_extract")
    graph.add_edge("parallel_extract", "embed_store")
    graph.add_edge("embed_store", "score")
    graph.add_edge("score", "llm_rank")
    graph.add_edge("llm_rank", "narrative_naming")
    graph.add_edge("narrative_naming", "clip_render")
    graph.add_edge("clip_render", END)

    return graph.compile()
