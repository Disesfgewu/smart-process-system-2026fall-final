CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS inspection_sessions (
    session_id uuid PRIMARY KEY,
    asset_code text NOT NULL,
    process_type text NOT NULL,
    image_uri text NOT NULL UNIQUE,
    status text NOT NULL CHECK (status IN ('pending', 'good', 'defect')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sensor_telemetry (
    reading_id uuid PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES inspection_sessions(session_id) ON DELETE CASCADE,
    ts timestamptz NOT NULL,
    bed_temp_c real,
    flow_rate_pct real,
    z_offset_mm real,
    spindle_amp real
);

CREATE INDEX IF NOT EXISTS idx_sensor_telemetry_session_ts
    ON sensor_telemetry (session_id, ts);

CREATE TABLE IF NOT EXISTS fewshot_exemplars (
    exemplar_id uuid PRIMARY KEY,
    defect_name text NOT NULL,
    crop_uri text NOT NULL,
    clip_emb vector(768) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_fewshot_exemplars_clip_emb
    ON fewshot_exemplars USING hnsw (clip_emb vector_cosine_ops);

CREATE TABLE IF NOT EXISTS anomaly_detections (
    det_id uuid PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES inspection_sessions(session_id) ON DELETE CASCADE,
    exemplar_id uuid NOT NULL REFERENCES fewshot_exemplars(exemplar_id),
    bbox_jsonb jsonb NOT NULL,
    score real NOT NULL,
    overlay_uri text NOT NULL,
    visual_emb vector(768) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag_chunks (
    chunk_id uuid PRIMARY KEY,
    doc_title text NOT NULL,
    page_no int NOT NULL,
    content_text text NOT NULL,
    text_emb vector(1536) NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_rag_chunks_doc_page_content
    ON rag_chunks (doc_title, page_no, md5(content_text));

CREATE INDEX IF NOT EXISTS idx_rag_chunks_text_emb
    ON rag_chunks USING hnsw (text_emb vector_cosine_ops);

CREATE INDEX IF NOT EXISTS idx_rag_chunks_content_fts
    ON rag_chunks USING gin (to_tsvector('simple', content_text));

CREATE TABLE IF NOT EXISTS skill_registry (
    skill_id uuid PRIMARY KEY,
    name text NOT NULL,
    version text NOT NULL,
    mcp_uri text NOT NULL,
    description text NOT NULL,
    requires text[] NOT NULL DEFAULT '{}',
    risk_level text NOT NULL CHECK (risk_level IN ('L0', 'L1', 'L2', 'L3')),
    exemplar_id uuid REFERENCES fewshot_exemplars(exemplar_id) ON DELETE SET NULL,
    body_md text NOT NULL,
    cp_score real NOT NULL,
    desc_emb vector(1536) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (name, version)
);

CREATE INDEX IF NOT EXISTS idx_skill_registry_desc_emb
    ON skill_registry USING hnsw (desc_emb vector_cosine_ops);

CREATE TABLE IF NOT EXISTS action_audit_logs (
    audit_id uuid PRIMARY KEY,
    session_id uuid REFERENCES inspection_sessions(session_id) ON DELETE SET NULL,
    skill_id uuid REFERENCES skill_registry(skill_id) ON DELETE SET NULL,
    router_backend text NOT NULL,
    risk_level text NOT NULL CHECK (risk_level IN ('L0', 'L1', 'L2', 'L3')),
    approved boolean,
    tool_trace_jsonb jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
