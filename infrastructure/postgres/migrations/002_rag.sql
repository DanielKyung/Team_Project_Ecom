BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS rag;
CREATE TABLE IF NOT EXISTS rag.review_embeddings (
    content_hash text PRIMARY KEY,
    embedding_model text NOT NULL CHECK (embedding_model = 'text-embedding-3-small'),
    embedding vector(1536) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS rag.documents (
    source text NOT NULL CHECK (source = 'musinsa'),
    category text NOT NULL,
    item_id text NOT NULL,
    review_id text NOT NULL,
    content text NOT NULL,
    content_hash text NOT NULL REFERENCES rag.review_embeddings(content_hash),
    product_name text NOT NULL,
    brand text NOT NULL,
    collected_date text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source, category, item_id, review_id)
);
CREATE INDEX IF NOT EXISTS ix_rag_documents_item ON rag.documents(item_id);
CREATE INDEX IF NOT EXISTS ix_rag_documents_hash ON rag.documents(content_hash);
COMMIT;
