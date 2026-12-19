"""모니터링 SQL 전용 저장·조회 경로 (Agent 자유 SQL과 분리)."""
from sqlalchemy import text
from database.operations.connection import get_monitoring_engine


def insert_usage(row):
    with get_monitoring_engine().begin() as conn:
        if row["request_id"]:
            conn.execute(text("INSERT INTO monitoring.llm_requests(request_id) VALUES (:request_id) ON CONFLICT DO NOTHING"), row)
        conn.execute(text("""
            INSERT INTO monitoring.llm_usage
            (call_id, request_id, provider, model, agent_name, input_tokens, output_tokens,
             total_tokens, cached_tokens, reasoning_tokens, estimated_cost_usd, latency_ms, status, usage_source)
            VALUES (CAST(:call_id AS uuid), :request_id, :provider, :model, :agent_name,
             :input_tokens, :output_tokens, :total_tokens, :cached_tokens, :reasoning_tokens,
             :estimated_cost_usd, :latency_ms, :status, :usage_source)
            ON CONFLICT (call_id) DO NOTHING
        """), row)


def summary(days):
    if days not in (1, 7, 30):
        raise ValueError("기간 오류")
    where = " WHERE created_at >= ((date_trunc('day', now() AT TIME ZONE 'Asia/Seoul') - (:days - 1) * interval '1 day') AT TIME ZONE 'Asia/Seoul')"
    fields = """count(*) AS calls, count(DISTINCT request_id) AS requests,
        sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,
        sum(total_tokens) AS total_tokens, sum(estimated_cost_usd) AS cost,
        count(*) FILTER (WHERE estimated_cost_usd IS NULL) AS cost_missing,
        count(*) FILTER (WHERE usage_source NOT IN ('api', 'local')) AS usage_missing,
        count(*) FILTER (WHERE status = 'error') AS errors,
        round(avg(latency_ms), 1) AS avg_ms"""
    base = " FROM monitoring.llm_usage" + where
    with get_monitoring_engine().connect() as conn:
        def query(sql):
            return [dict(row) for row in conn.execute(text(sql), {"days": days}).mappings()]
        return {"summary": query("SELECT " + fields + base)[0],
                "models": query("SELECT provider, model, " + fields + base + " GROUP BY provider, model ORDER BY calls DESC"),
                "agents": query("SELECT agent_name, " + fields + base + " GROUP BY agent_name ORDER BY calls DESC"),
                "daily": query("SELECT (created_at AT TIME ZONE 'Asia/Seoul')::date AS day, " + fields + base + " GROUP BY day ORDER BY day"),
                "recent": query("SELECT created_at, request_id, model, agent_name, total_tokens, status, usage_source FROM monitoring.llm_usage" + where + " ORDER BY created_at DESC LIMIT 50")}
