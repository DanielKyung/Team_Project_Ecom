"""E5-small CPU 추론. 긴 텍스트는 토큰 단위로 나누고 문서 벡터 하나로 합칩니다."""
from functools import lru_cache
from threading import Lock

MODEL = 'intfloat/multilingual-e5-small'
_LOCK = Lock()


@lru_cache(maxsize=1)
def _runtime():
    # 로컬 모드를 사용하는 경우에만 선택 의존성과 모델을 로딩
    import onnxruntime as ort
    from huggingface_hub import hf_hub_download
    from huggingface_hub.errors import LocalEntryNotFoundError
    from tokenizers import Tokenizer

    def model_file(filename):
        # 이미 받은 모델은 네트워크 없이 재사용
        try:
            return hf_hub_download(MODEL, filename, local_files_only=True)
        except LocalEntryNotFoundError:
            return hf_hub_download(MODEL, filename)

    tokenizer = Tokenizer.from_file(model_file('tokenizer.json'))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    session = ort.InferenceSession(model_file('onnx/model.onnx'),
                                   providers=['CPUExecutionProvider'])
    return tokenizer, session


def _chunks(tokenizer, text, prefix):
    # 원문 토큰을 분할한 후 각 구간에 E5 prefix와 특수 토큰을 적용
    ids = tokenizer.encode(text, add_special_tokens=False).ids
    if len(ids) <= 480:
        return [prefix + text]
    result = []
    for start in range(0, len(ids), 480):
        part = tokenizer.decode(ids[start:start+480], skip_special_tokens=False)
        result.append(prefix + part)
    return result


def encode(texts, *, query=False):
    import numpy as np
    if not texts:
        return [], 0
    # 최초 중복 로딩 및 공유 토크나이저 설정의 경쟁 방지
    with _LOCK:
        tokenizer, session = _runtime()
        prefix = 'query: ' if query else 'passage: '
        pieces = []
        for index, text in enumerate(texts):
            pieces.extend((index, chunk) for chunk in _chunks(tokenizer, text, prefix))
        tokenizer.enable_truncation(max_length=512)
        tokenizer.enable_padding()
        pooled = np.zeros((len(texts), 384), dtype=np.float64)
        token_count = 0
        try:
            for start in range(0, len(pieces), 8):
                batch = pieces[start:start+8]
                encoded = tokenizer.encode_batch([text for _, text in batch])
                inputs = {name: np.array([getattr(item, attr) for item in encoded], dtype=np.int64)
                          for name, attr in [('input_ids', 'ids'), ('attention_mask', 'attention_mask'),
                                             ('token_type_ids', 'type_ids')]}
                hidden = session.run(None, {item.name: inputs[item.name] for item in session.get_inputs()})[0]
                mask = inputs['attention_mask'][..., None]
                weights = mask.sum(axis=1)
                vectors = (hidden * mask).sum(axis=1) / weights
                # 각 구간의 평균을 유효 토큰 수로 가중합
                for (index, _), vector, weight in zip(batch, vectors, weights[:, 0], strict=True):
                    pooled[index] += vector * weight
                token_count += int(mask.sum())
        finally:
            tokenizer.no_truncation()
            tokenizer.no_padding()
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        if not np.isfinite(pooled).all() or (norms == 0).any():
            raise ValueError('로컬 임베딩 결과 오류')
        return (pooled / norms).tolist(), token_count
