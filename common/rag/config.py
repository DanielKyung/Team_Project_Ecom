"""프로세스 환경변수로 검색 및 적재에 동일한 모델을 선택합니다."""
import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / '.env', override=False)


@dataclass(frozen=True)
class EmbeddingConfig:
    provider: str
    model: str
    dimension: int


MODELS = {
    'local': EmbeddingConfig('local', 'intfloat/multilingual-e5-small', 384),
    'openai': EmbeddingConfig('openai', 'text-embedding-3-small', 1536),
}


def get_config():
    provider = os.getenv('RAG_EMBEDDING_PROVIDER', 'local').strip().lower()
    if provider not in MODELS:
        raise ValueError('RAG_EMBEDDING_PROVIDER는 local 또는 openai여야 합니다')
    return MODELS[provider]
