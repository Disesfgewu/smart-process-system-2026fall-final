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

-- AI4I 2020 predictive-maintenance readings (seeded). machine_id and ts are simulated from the
-- UDI (see src/services/seeding/sources/ai4i.py); the raw dataset has no machine or time columns.
CREATE TABLE IF NOT EXISTS machine_readings (
    udi int PRIMARY KEY,
    machine_id text NOT NULL,
    ts timestamptz NOT NULL,
    product_id text NOT NULL,
    product_type text NOT NULL CHECK (product_type IN ('L', 'M', 'H')),
    air_temp_k double precision NOT NULL,
    process_temp_k double precision NOT NULL,
    rotational_speed_rpm double precision NOT NULL,
    torque_nm double precision NOT NULL,
    tool_wear_min double precision NOT NULL,
    machine_failure boolean NOT NULL,
    twf boolean NOT NULL,
    hdf boolean NOT NULL,
    pwf boolean NOT NULL,
    osf boolean NOT NULL,
    rnf boolean NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_machine_readings_machine_ts
    ON machine_readings (machine_id, ts);

-- Maintenance tickets opened (after L2 approval) for a machine or an inspection session.
CREATE TABLE IF NOT EXISTS maintenance_tickets (
    ticket_id uuid PRIMARY KEY,
    machine_id text,
    session_id uuid REFERENCES inspection_sessions(session_id) ON DELETE SET NULL,
    summary text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (machine_id IS NULL OR session_id IS NULL)
);

CREATE INDEX IF NOT EXISTS idx_maintenance_tickets_created
    ON maintenance_tickets (created_at DESC);

-- Derived tables (DINOv2 vectors, VLM answer cache, score calibrations). They hold no seed data:
-- `seed` keeps them, and `Repositories.ensure_schema` (api, mcp, seed) creates them if missing.

CREATE TABLE IF NOT EXISTS image_embeddings (
    dataset text NOT NULL,
    sample_id text NOT NULL,
    model_id text NOT NULL,
    sha256 text NOT NULL,
    embedding vector(768) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (dataset, sample_id, model_id)
);

CREATE INDEX IF NOT EXISTS idx_image_embeddings_embedding
    ON image_embeddings USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS vlm_observations (
    observation_id uuid PRIMARY KEY,
    query_sha256 text NOT NULL,
    reference_sha256 text NOT NULL,
    exemplar_sha256 text NOT NULL,
    checklist_sha256 text NOT NULL,
    prompt_version text NOT NULL,
    provider text NOT NULL,
    model_name text NOT NULL,
    effort text NOT NULL,
    defect boolean NOT NULL,
    confidence double precision NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    anomaly_score double precision NOT NULL CHECK (anomaly_score >= 0 AND anomaly_score <= 1),
    reason text NOT NULL,
    backend text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (
        query_sha256, reference_sha256, exemplar_sha256, checklist_sha256,
        prompt_version, provider, model_name, effort
    )
);

-- scorer: 'vlm' (checklist, model, reference policy, exemplar digest, prompt version and
-- reference id set) or a local scorer such as 'patchcore:wrn50' / 'winclip:vit-b16' (those
-- columns NULL). VLM rows from before the visual-input columns keep them NULL (legacy).
CREATE TABLE IF NOT EXISTS score_calibrations (
    calibration_id uuid PRIMARY KEY,
    scorer text NOT NULL DEFAULT 'vlm',
    checklist_sha256 text,
    provider text,
    model_name text,
    effort text,
    reference_policy text CHECK (reference_policy IN ('fixed', 'nearest')),
    exemplar_sha256 text,
    prompt_version text,
    reference_id text,
    method text NOT NULL CHECK (method IN ('good_max')),
    threshold double precision NOT NULL CHECK (threshold >= 0 AND threshold <= 1),
    dataset text NOT NULL,
    category text NOT NULL,
    sample_ids text[] NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Tables created before the scorer column: add it (existing rows are VLM calibrations).
ALTER TABLE score_calibrations ADD COLUMN IF NOT EXISTS scorer text NOT NULL DEFAULT 'vlm';
ALTER TABLE score_calibrations ALTER COLUMN checklist_sha256 DROP NOT NULL;
ALTER TABLE score_calibrations ALTER COLUMN provider DROP NOT NULL;
ALTER TABLE score_calibrations ALTER COLUMN model_name DROP NOT NULL;
ALTER TABLE score_calibrations ALTER COLUMN effort DROP NOT NULL;
ALTER TABLE score_calibrations ALTER COLUMN reference_policy DROP NOT NULL;
-- Tables created before the visual-input columns: add them NULL (old rows stay, as legacy).
ALTER TABLE score_calibrations ADD COLUMN IF NOT EXISTS exemplar_sha256 text;
ALTER TABLE score_calibrations ADD COLUMN IF NOT EXISTS prompt_version text;
ALTER TABLE score_calibrations ADD COLUMN IF NOT EXISTS reference_id text;

CREATE INDEX IF NOT EXISTS idx_score_calibrations_scope
    ON score_calibrations (
        checklist_sha256, provider, model_name, effort, reference_policy, created_at DESC
    );
