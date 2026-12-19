"""OpenAI 및 로컬 임베딩을 동일한 인터페이스로 제공합니다."""
import math
import os
from time import perf_counter
from common.rag.config import get_config


def vector_literal(vector, dimension=None):
    dimension = get_config().dimension if dimension is None else dimension
    if len(vector) != dimension or not all(math.isfinite(v) for v in vector):
        raise ValueError('잘못된 임베딩 벡터')
    if not any(vector):
        raise ValueError('영벡터는 코사인 검색에 사용할 수 없습니다')
    return '[' + ','.join(str(float(v)) for v in vector) + ']'


def embed(texts, *, run_id, operation, config=None):
    config = config or get_config()
    from common.llm_usage.collector import record
    if not texts:
        return []
    # 외부 전송은 기존 명시적 허용 정책을 그대로 유지
    if config.provider == 'openai' and os.getenv('CART_SIGNAL_RAG_EXTERNAL') != '1':
        raise RuntimeError('RAG 외부 임베딩 전송이 비활성화되어 있습니다')
    start = perf_counter()
    try:
        if config.provider == 'local':
            from common.rag.local_embedding import encode
            vectors, count = encode(texts, query=operation == 'rag_query_embedding')
            usage = {'input_tokens': count, 'output_tokens': 0, 'total_tokens': count, 'cached_tokens': 0}
        else:
            from openai import OpenAI
            with OpenAI(timeout=60, max_retries=2) as client:
                response = client.embeddings.create(model=config.model, input=texts, dimensions=config.dimension)
            ordered = sorted(response.data, key=lambda item: item.index)
            if [item.index for item in ordered] != list(range(len(texts))):
                raise ValueError('임베딩 응답 개수 또는 순서 오류')
            vectors = [item.embedding for item in ordered]
            usage = {'input_tokens': response.usage.prompt_tokens, 'output_tokens': 0,
                     'total_tokens': response.usage.total_tokens, 'cached_tokens': 0}
        if len(vectors) != len(texts):
            raise ValueError('임베딩 응답 개수 오류')
        result = [vector_literal(vector, config.dimension) for vector in vectors]
    except Exception:
        record(config.provider, config.model, operation, status='error', run_id=run_id,
               latency_ms=int((perf_counter()-start)*1000))
        raise
    record(config.provider, config.model, operation, usage, run_id=run_id,
           latency_ms=int((perf_counter()-start)*1000))
    return result
