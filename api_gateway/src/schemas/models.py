from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
from datetime import datetime


class SearchResult(BaseModel):
    id: str
    text: str
    score: float
    metadata: Dict[str, Any] = {}


class Citation(BaseModel):
    index: int
    source_id: str
    text: str
    score: float
    metadata: Dict[str, Any] = {}


class ChatTurn(BaseModel):
    """One earlier exchange in the conversation, sent back by the client."""
    question: str = Field(..., min_length=1, max_length=2000)
    answer: str = Field(..., max_length=8000)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    # Passages given to the LLM. 6: with the fine-tuned model and HyDE the
    # right passage is in the top 5 for 0.72 of benchmark questions and the
    # top 10 for 0.79 (docs/RETRIEVAL_EXPERIMENTS.md); each passage costs
    # ~250 prompt tokens against the provider's tokens-per-minute quota.
    top_k: int = Field(default=6, ge=1, le=20)
    include_citations: bool = Field(default=True)
    # Earlier turns of this conversation, oldest first. Lets follow-ups such
    # as "what about the second element?" be understood. Only the most recent
    # few are used (MAX_HISTORY_TURNS in llm_client.py).
    history: List[ChatTurn] = Field(default_factory=list, max_length=20)


class AskResponse(BaseModel):
    answer: str
    citations: List[Citation] = []
    search_latency_ms: float
    llm_latency_ms: float
    total_latency_ms: float
    model: str
    partial: bool = False
    search_results_count: int = 0
    cached: bool = False
    # For a follow-up: the standalone question that was actually searched for.
    standalone_question: Optional[str] = None
    # False: no retrieved passage answered the question, so this is a general
    # answer from the language model without Charge Book citations.
    grounded: bool = True
    # True: the answer hit the output-token limit and ends mid-way.
    truncated: bool = False
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class SearchRequest(BaseModel):
    """Retrieval only: embed the question and return ranked chunks, no LLM."""
    question: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=10, ge=1, le=50)


class SearchResponse(BaseModel):
    results: List[SearchResult]
    partial: bool = False
    embed_latency_ms: float
    search_latency_ms: float
    total_latency_ms: float


class HealthResponse(BaseModel):
    status: str
    healthy: bool
    router_connected: bool
    embedding_model_loaded: bool
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class SystemHealthResponse(BaseModel):
    status: str
    cpu_percent: float
    memory_percent: float
    memory_available_mb: float
    swap_percent: float
    disk_percent: float
    uptime_seconds: float
    timestamp: datetime = Field(default_factory=datetime.utcnow)