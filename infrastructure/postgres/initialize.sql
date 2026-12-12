-- CART SIGNAL PostgreSQL 기반 환경 초기화

BEGIN;

-- 벡터 검색 확장 활성화
CREATE EXTENSION IF NOT EXISTS vector;

-- LLM 사용량 및 운영 모니터링
CREATE SCHEMA IF NOT EXISTS monitoring;

-- RAG 및 벡터 검색
CREATE SCHEMA IF NOT EXISTS rag;

COMMIT;
