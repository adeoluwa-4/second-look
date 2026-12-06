-- 0001_init.sql: SecondLook schema v1 (M1-INT-03, MASTER_SPEC §5.1, §7.3, §7.6, §7.7, §10).
--
-- Schema-neutral: no object name carries a schema. scripts/db_migrate.py runs
-- `CREATE SCHEMA IF NOT EXISTS <s>; SET LOCAL search_path TO <s>` first, so this one
-- file builds `public` (the app) and `test` (O10: test schema in the same project).
--
-- Idempotent: every statement is IF NOT EXISTS, OR REPLACE, or a guarded DO block,
-- so applying it twice to the same schema is a no-op the second time.
--
-- Privacy (§10, ADR-0006): no column holds image, thumbnail, image URL or audio data.
-- Frames keep status and metadata only; messages keep question and answer text only.
--
-- Enums and CHECK constraints mirror shared/secondlook_shared/contracts (§7.5 "DB:
-- constraints and enums mirror the contracts"); tests/db/ checks they stay in step.
-- The backend is the sole writer (P3) and connects as the table owner.

-- Refuse to run without a target schema (search_path not set or schema missing).
DO $$
BEGIN
    IF current_schema() IS NULL OR current_schema() IN ('pg_catalog', 'information_schema') THEN
        RAISE EXCEPTION 'set search_path to the target schema (public or test) first';
    END IF;
END
$$;

-- ---------------------------------------------------------------------------
-- Enums (contract Literals). CREATE TYPE has no IF NOT EXISTS, so each is guarded
-- and looked up in the current schema only, so public and test each get their own.
-- ---------------------------------------------------------------------------

-- contracts.vision.FrameStatus
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
                   WHERE t.typname = 'frame_status' AND n.nspname = current_schema()) THEN
        CREATE TYPE frame_status AS ENUM ('queued', 'skipped_duplicate', 'skipped_blurry', 'dropped_queue_full', 'already_received', 'running', 'completed', 'failed', 'expired');
    END IF;
END
$$;

-- contracts.vision.ScreeningDecision.reason
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
                   WHERE t.typname = 'screening_reason' AND n.nspname = current_schema()) THEN
        CREATE TYPE screening_reason AS ENUM ('anchor', 'changed', 'duplicate', 'blurry');
    END IF;
END
$$;

-- contracts.text.Intent
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
                   WHERE t.typname = 'intent' AND n.nspname = current_schema()) THEN
        CREATE TYPE intent AS ENUM ('find_item', 'reject_match', 'identify_person', 'unknown');
    END IF;
END
$$;

-- contracts.assistant.Outcome
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
                   WHERE t.typname = 'outcome' AND n.nspname = current_schema()) THEN
        CREATE TYPE outcome AS ENUM ('answered', 'no_match', 'needs_clarification', 'storage_unavailable', 'unsupported');
    END IF;
END
$$;

-- contracts.assistant.AssistantResponse.input_mode (QueryText.input_mode is a subset)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
                   WHERE t.typname = 'input_mode' AND n.nspname = current_schema()) THEN
        CREATE TYPE input_mode AS ENUM ('native_text', 'whisper_audio', 'typed');
    END IF;
END
$$;

-- contracts.text.ParsedQuestion.parser
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
                   WHERE t.typname = 'parser_kind' AND n.nspname = current_schema()) THEN
        CREATE TYPE parser_kind AS ENUM ('llm', 'rules');
    END IF;
END
$$;

-- contracts.text.ParsedQuestion.reply
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
                   WHERE t.typname = 'yes_no' AND n.nspname = current_schema()) THEN
        CREATE TYPE yes_no AS ENUM ('yes', 'no');
    END IF;
END
$$;

-- ---------------------------------------------------------------------------
-- Migration bookkeeping (written by scripts/db_migrate.py)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- Rooms and reference embeddings (§5.3 A)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rooms (
    room_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name       text NOT NULL CHECK (name = btrim(name) AND char_length(name) BETWEEN 1 AND 60),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- One DINOv2-S vector per reference image (§7.4: 384 floats). float4[] rather than
-- pgvector, which the spec leaves optional; matching happens in memory on the worker.
-- The image itself is never stored.
CREATE TABLE IF NOT EXISTS room_references (
    ref_id     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    room_id    uuid NOT NULL REFERENCES rooms (room_id) ON DELETE CASCADE,
    embedding  float4[] NOT NULL CHECK (
        array_ndims(embedding) = 1
        AND cardinality(embedding) = 384
        AND array_position(embedding, NULL) IS NULL
    ),
    model      text NOT NULL CHECK (char_length(model) BETWEEN 1 AND 200),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS room_references_room_id ON room_references (room_id);

-- Global reference version (FrameAnalysis.refs_version): one row, bumped in the same
-- transaction as any change to room_references, including a room delete.
CREATE TABLE IF NOT EXISTS reference_state (
    singleton    boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    refs_version integer NOT NULL DEFAULT 0 CHECK (refs_version >= 0),
    updated_at   timestamptz NOT NULL DEFAULT now()
);
INSERT INTO reference_state (singleton) VALUES (true) ON CONFLICT (singleton) DO NOTHING;

-- ---------------------------------------------------------------------------
-- Capture sessions and frames (§5.3 B, §7.6). Frames: status and metadata only.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS capture_sessions (
    session_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    started_at timestamptz NOT NULL DEFAULT now(),
    ended_at   timestamptz CHECK (ended_at IS NULL OR ended_at >= started_at)  -- null = open
);

CREATE TABLE IF NOT EXISTS frames (
    frame_id          uuid PRIMARY KEY,  -- client-generated; claim = INSERT ... ON CONFLICT DO NOTHING
    session_id        uuid NOT NULL REFERENCES capture_sessions (session_id),
    captured_at       timestamptz NOT NULL,
    captured_at_flagged boolean NOT NULL DEFAULT false,  -- §7.1: before session start minus 2 min
    received_at       timestamptz NOT NULL DEFAULT now(),
    status            frame_status NOT NULL,
    is_anchor         boolean NOT NULL DEFAULT false,
    screening_reason  screening_reason,
    refs_version      integer CHECK (refs_version >= 0),
    room_match_score  real CHECK (room_match_score BETWEEN 0 AND 1),  -- similarity, not probability
    model             text CHECK (char_length(model) BETWEEN 1 AND 200),
    processing_ms     integer CHECK (processing_ms >= 0),
    error             text CHECK (char_length(error) BETWEEN 1 AND 500),  -- reason only, no image data
    updated_at        timestamptz NOT NULL DEFAULT now()
);
-- still_processing (queued/running in the active session) and session counts.
CREATE INDEX IF NOT EXISTS frames_session_status ON frames (session_id, status);
-- §7.6 retention: prune terminal frames after the retry window.
CREATE INDEX IF NOT EXISTS frames_status_received_at ON frames (status, received_at);

-- ---------------------------------------------------------------------------
-- Sightings (§7.3 VisionSighting / SightingView, §7.6 merge rule)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sightings (
    sighting_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id     uuid NOT NULL REFERENCES capture_sessions (session_id),
    -- First frame (first_seen_at) and latest merged frame (continuity check). Frames a
    -- sighting references cannot be deleted, which is the §7.6 retention rule.
    frame_id       uuid NOT NULL REFERENCES frames (frame_id),
    last_frame_id  uuid NOT NULL REFERENCES frames (frame_id),
    item           text NOT NULL CHECK (item = lower(btrim(item)) AND char_length(item) BETWEEN 1 AND 40),
    attributes     text[] NOT NULL DEFAULT '{}' CHECK (array_ndims(attributes) IS NULL OR (array_ndims(attributes) = 1 AND cardinality(attributes) <= 3)),
    detail         text CHECK (detail = btrim(detail) AND char_length(detail) BETWEEN 1 AND 80),
    location       text NOT NULL CHECK (location = btrim(location) AND char_length(location) BETWEEN 1 AND 120),
    location_norm  text NOT NULL CHECK (char_length(location_norm) BETWEEN 1 AND 120),  -- merge key
    room_id        uuid REFERENCES rooms (room_id) ON DELETE SET NULL,  -- null: unknown (doorway) or room deleted
    room_tentative boolean NOT NULL DEFAULT false,
    bbox           real[] CHECK (
        bbox IS NULL OR (
            array_ndims(bbox) = 1 AND cardinality(bbox) = 4
            AND bbox[1] BETWEEN 0 AND 1 AND bbox[2] BETWEEN 0 AND 1
            AND bbox[3] BETWEEN 0 AND 1 AND bbox[4] BETWEEN 0 AND 1
            AND bbox[1] <= bbox[3] AND bbox[2] <= bbox[4]
        )
    ),
    first_seen_at  timestamptz NOT NULL,  -- captured_at of the first frame; never changes
    last_seen_at   timestamptz NOT NULL,  -- SightingView.seen_at; monotonic
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    CHECK (last_seen_at >= first_seen_at)
);
-- Search: item, newest first, fixed tie-break (§7.7).
CREATE INDEX IF NOT EXISTS sightings_item_last_seen ON sightings (item, last_seen_at DESC, sighting_id);
-- Merge candidates: same session and item, recent (§7.6.5).
CREATE INDEX IF NOT EXISTS sightings_session_item_last_seen ON sightings (session_id, item, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS sightings_room_id ON sightings (room_id);
CREATE INDEX IF NOT EXISTS sightings_frame_id ON sightings (frame_id);
CREATE INDEX IF NOT EXISTS sightings_last_frame_id ON sightings (last_frame_id);

-- §7.6.6 monotonic time, enforced in the database as well as in the backend:
-- first_seen_at never changes; last_seen_at = greatest(old, new).
CREATE OR REPLACE FUNCTION sightings_keep_time_monotonic() RETURNS trigger
LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
    NEW.first_seen_at := OLD.first_seen_at;
    NEW.last_seen_at := greatest(OLD.last_seen_at, NEW.last_seen_at);
    RETURN NEW;
END
$$;
CREATE OR REPLACE TRIGGER sightings_keep_time_monotonic
    BEFORE UPDATE ON sightings
    FOR EACH ROW EXECUTE FUNCTION sightings_keep_time_monotonic();

-- ---------------------------------------------------------------------------
-- Conversations, searches and messages (§7.7)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS conversations (
    conversation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    -- §7.7 clarification: suggested_item awaiting yes/no; never searched until "yes".
    pending_item    text CHECK (pending_item = lower(btrim(pending_item)) AND char_length(pending_item) BETWEEN 1 AND 40),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

-- One row per find_item question. candidate_ids is the frozen order (attribute match
-- desc, seen_at desc, sighting_id asc); offered_ids grows as reject_match offers the
-- next distinct entry. A new item request deactivates the previous search.
CREATE TABLE IF NOT EXISTS searches (
    search_id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id uuid NOT NULL REFERENCES conversations (conversation_id) ON DELETE CASCADE,
    item            text NOT NULL CHECK (item = lower(btrim(item)) AND char_length(item) BETWEEN 1 AND 40),
    attributes      text[] NOT NULL DEFAULT '{}' CHECK (array_ndims(attributes) IS NULL OR (array_ndims(attributes) = 1 AND cardinality(attributes) <= 3)),
    candidate_ids   uuid[] NOT NULL DEFAULT '{}',
    offered_ids     uuid[] NOT NULL DEFAULT '{}',
    active          boolean NOT NULL DEFAULT true,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
-- At most one active search per conversation.
CREATE UNIQUE INDEX IF NOT EXISTS searches_one_active ON searches (conversation_id) WHERE active;

-- One row per question/answer exchange (AssistantResponse). Text only: no audio.
CREATE TABLE IF NOT EXISTS messages (
    request_id          uuid PRIMARY KEY,
    conversation_id     uuid NOT NULL REFERENCES conversations (conversation_id) ON DELETE CASCADE,
    search_id           uuid REFERENCES searches (search_id) ON DELETE SET NULL,
    input_mode          input_mode NOT NULL,
    transcript          text NOT NULL CHECK (char_length(transcript) <= 2000),  -- question text; may be empty (silence)
    answer              text NOT NULL CHECK (char_length(answer) BETWEEN 1 AND 500),  -- shown AND spoken
    outcome             outcome NOT NULL,
    intent              intent NOT NULL,
    item                text CHECK (item = lower(btrim(item)) AND char_length(item) BETWEEN 1 AND 40),
    attributes          text[] NOT NULL DEFAULT '{}' CHECK (array_ndims(attributes) IS NULL OR (array_ndims(attributes) = 1 AND cardinality(attributes) <= 3)),
    reply               yes_no,
    suggested_item      text CHECK (suggested_item = lower(btrim(suggested_item)) AND char_length(suggested_item) BETWEEN 1 AND 40),
    parser              parser_kind,  -- null when nothing was parsed (e.g. an empty transcript)
    source_sighting_ids uuid[] NOT NULL DEFAULT '{}',
    has_more_matches    boolean NOT NULL DEFAULT false,
    still_processing    boolean NOT NULL DEFAULT false,
    stt_ms              integer CHECK (stt_ms >= 0),
    total_ms            integer CHECK (total_ms >= 0),
    created_at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_conversation_created ON messages (conversation_id, created_at);
CREATE INDEX IF NOT EXISTS searches_conversation_id ON searches (conversation_id);
CREATE INDEX IF NOT EXISTS messages_search_id ON messages (search_id);

-- ---------------------------------------------------------------------------
-- Row level security: on, with no policies. The backend connects as the table owner
-- (session pooler), which bypasses RLS; Supabase's public Data API roles (anon,
-- authenticated) see nothing. No-op if already enabled.
-- ---------------------------------------------------------------------------
ALTER TABLE schema_migrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE rooms ENABLE ROW LEVEL SECURITY;
ALTER TABLE room_references ENABLE ROW LEVEL SECURITY;
ALTER TABLE reference_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE capture_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE frames ENABLE ROW LEVEL SECURITY;
ALTER TABLE sightings ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE searches ENABLE ROW LEVEL SECURITY;
ALTER TABLE messages ENABLE ROW LEVEL SECURITY;
