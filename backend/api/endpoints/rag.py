"""인증된 외부 서비스용 리뷰 의미 검색 인터페이스."""
import logging
from fastapi import APIRouter, Depends, HTTPException
from backend.api.security import authenticated_user
from backend.schemas.rag import RagSearchRequest, RagSearchResponse
from common.rag import repository, service

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post('/rag/search', response_model=RagSearchResponse, tags=['RAG'])
def search(request: RagSearchRequest, user_id: str = Depends(authenticated_user)):
    try:
        return service.search(**request.model_dump())
    except Exception as exc:
        logger.warning('RAG_SEARCH_FAILED | %s', type(exc).__name__)
        raise HTTPException(503, 'RAG 검색을 실행할 수 없습니다.') from None


@router.get('/rag/status', tags=['RAG'])
def status(user_id: str = Depends(authenticated_user)):
    try:
        return repository.status()
    except Exception:
        raise HTTPException(503, 'RAG DB 상태를 확인할 수 없습니다.') from None


@router.get('/health/rag', tags=['Health'])
def health(user_id: str = Depends(authenticated_user)):
    result = status(user_id)
    if result['status'] != 'ready':
        raise HTTPException(503, detail={'rag': result['status']})
    return {'rag': 'ok'}
