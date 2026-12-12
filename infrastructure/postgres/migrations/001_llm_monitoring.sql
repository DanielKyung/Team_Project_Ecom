BEGIN;
CREATE SCHEMA IF NOT EXISTS monitoring;
CREATE TABLE IF NOT EXISTS monitoring.llm_requests (
    request_id text PRIMARY KEY,
    first_observed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS monitoring.llm_usage (
    call_id uuid PRIMARY KEY,
    request_id text REFERENCES monitoring.llm_requests(request_id),
    provider text NOT NULL,
    model text NOT NULL,
    agent_name text NOT NULL,
    input_tokens bigint CHECK (input_tokens >= 0),
    output_tokens bigint CHECK (output_tokens >= 0),
    total_tokens bigint CHECK (total_tokens >= 0),
    cached_tokens bigint CHECK (cached_tokens >= 0 AND cached_tokens <= input_tokens),
    reasoning_tokens bigint CHECK (reasoning_tokens >= 0 AND reasoning_tokens <= output_tokens),
    estimated_cost_usd numeric(20,10) CHECK (estimated_cost_usd >= 0),
    latency_ms bigint NOT NULL CHECK (latency_ms >= 0),
    status text NOT NULL CHECK (status IN ('success','error')),
    usage_source text NOT NULL CHECK (usage_source IN ('api','partial','missing')),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_llm_usage_created_at ON monitoring.llm_usage(created_at);
CREATE INDEX IF NOT EXISTS ix_llm_usage_request_id ON monitoring.llm_usage(request_id);
COMMIT;
