"""리뷰 정제 및 원본 식별자 보존."""
import hashlib
import re
import unicodedata

from common.rag.config import get_config


def clean_text(value: str) -> str:
    # 일부 식별정보만 자동 마스킹: 완전한 비식별화는 별도 검토 필요
    text = unicodedata.normalize('NFC', value)
    text = re.sub(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', '[EMAIL]', text)
    text = re.sub(r'(?<!\d)01[016789][-\s]?\d{3,4}[-\s]?\d{4}(?!\d)', '[PHONE]', text)
    text = re.sub(r'(?<!\d)\d{6}[- ]?[1-4]\d{6}(?!\d)', '[ID_NUMBER]', text)
    return ' '.join(text.split())


def content_hash(text: str, model=None) -> str:
    return hashlib.sha256(((model or get_config().model) + '\0' + text).encode('utf-8')).hexdigest()


def load_documents(model=None):
    from agent_system.common_tools.external_data.musinsa_sample import musinsa_snapshot
    import pandas as pd

    model = model or get_config().model
    snapshot = musinsa_snapshot()
    products = snapshot['products']
    reviews = snapshot['reviews']
    keys = ['category', 'item_id']
    required = {*keys, 'review_id', 'review'}
    if not required.issubset(reviews.columns) or reviews[list(required)].isna().any().any():
        raise ValueError('리뷰 필수 컬럼 또는 값 누락')
    if reviews.duplicated(keys + ['review_id']).any():
        raise ValueError('리뷰 복합 키 중복')
    merged = reviews.merge(products[keys + ['name', 'brand']], on=keys,
                           how='left', validate='many_to_one', indicator=True)
    if (merged['_merge'] != 'both').any():
        raise ValueError('상품 연결 실패')
    documents = []
    for row in merged.to_dict('records'):
        content = clean_text(str(row['review']))
        if not content:
            continue
        date = row.get('collected_date')
        documents.append(dict(source='musinsa', category=str(row['category']),
                              item_id=str(row['item_id']), review_id=str(row['review_id']),
                              content=content, content_hash=content_hash(content, model), embedding_model=model,
                              product_name=str(row['name']), brand=str(row['brand']),
                              collected_date=None if pd.isna(date) else str(date)))
    if not documents:
        raise ValueError('유효한 리뷰가 없습니다')
    return documents
