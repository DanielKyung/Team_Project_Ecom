"""RAG API 입력 검증 및 응답 규격."""
from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator


class RagSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    source: Literal['musinsa'] = 'musinsa'
    category: str | None = Field(default=None, max_length=100)
    product_ids: list[str] = Field(default_factory=list, max_length=100)
    top_k: int = Field(default=10, ge=1, le=50)
    min_similarity: float | None = Field(default=None, ge=-1, le=1)

    search_mode: Literal['vector', 'keyword', 'hybrid'] = 'vector'

    @model_validator(mode='after')
    def validate_mode(self):
        if self.search_mode != 'vector' and self.min_similarity is not None:
            raise ValueError('min_similarity는 vector 검색에서만 지원합니다')
        return self

    @field_validator('query', 'category')
    @classmethod
    def nonblank(cls, value):
        if value is not None and not value.strip():
            raise ValueError('공백만 입력할 수 없습니다')
        return value

    @field_validator('product_ids')
    @classmethod
    def valid_ids(cls, values):
        if any(not value.strip() or len(value)>100 for value in values):
            raise ValueError('상품 ID가 유효하지 않습니다')
        return values


class RagSearchResult(BaseModel):
    source: str
    category: str
    product_id: str
    review_id: str
    product_name: str
    brand: str
    collected_date: str | None = None
    content: str
    similarity: float | None = None


class RagSearchResponse(BaseModel):
    search_mode: Literal['vector', 'keyword', 'hybrid'] = 'vector'
    request_id: str
    embedding_model: str
    retrieved_count: int
    retrieval_ms: float
    total_ms: float
    results: list[RagSearchResult]
