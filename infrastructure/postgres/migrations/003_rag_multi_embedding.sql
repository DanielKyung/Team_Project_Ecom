BEGIN;
-- 기존 OpenAI 벡터 및 문서 보존. 이미 적용한 경우 재실행 가능.
ALTER TABLE rag.review_embeddings DROP CONSTRAINT IF EXISTS review_embeddings_embedding_model_check;
ALTER TABLE rag.review_embeddings ALTER COLUMN embedding TYPE vector;
ALTER TABLE rag.review_embeddings ADD CONSTRAINT review_embeddings_embedding_model_check CHECK (
    (embedding_model = 'text-embedding-3-small' AND vector_dims(embedding) = 1536)
    OR (embedding_model = 'intfloat/multilingual-e5-small' AND vector_dims(embedding) = 384)
);
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='rag.review_embeddings'::regclass AND conname='uq_rag_embedding_hash_model') THEN
        ALTER TABLE rag.review_embeddings ADD CONSTRAINT uq_rag_embedding_hash_model UNIQUE(content_hash, embedding_model);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='rag' AND table_name='documents' AND column_name='embedding_model') THEN
        ALTER TABLE rag.documents ADD COLUMN embedding_model text NOT NULL DEFAULT 'text-embedding-3-small';
        ALTER TABLE rag.documents ALTER COLUMN embedding_model DROP DEFAULT;
        ALTER TABLE rag.documents DROP CONSTRAINT documents_pkey;
        ALTER TABLE rag.documents ADD PRIMARY KEY(source, category, item_id, review_id, embedding_model);
        ALTER TABLE rag.documents DROP CONSTRAINT documents_content_hash_fkey;
        ALTER TABLE rag.documents ADD CONSTRAINT documents_embedding_fkey FOREIGN KEY(content_hash, embedding_model)
            REFERENCES rag.review_embeddings(content_hash, embedding_model);
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS ix_rag_embeddings_model ON rag.review_embeddings(embedding_model);
CREATE INDEX IF NOT EXISTS ix_rag_documents_model ON rag.documents(embedding_model);
-- 로컬 토큰 계측을 외부 API 사용량과 구분합니다.
DO $$ BEGIN
    IF to_regclass('monitoring.llm_usage') IS NOT NULL THEN
        ALTER TABLE monitoring.llm_usage DROP CONSTRAINT IF EXISTS llm_usage_usage_source_check;
        ALTER TABLE monitoring.llm_usage ADD CONSTRAINT llm_usage_usage_source_check
            CHECK (usage_source IN ('api', 'partial', 'missing', 'local'));
    END IF;
END $$;
COMMIT;
