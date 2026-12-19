
CREATE FUNCTION public.sync_note() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    gone boolean := TG_OP = 'DELETE';
    rec jsonb;
    owner uuid;
    target uuid;
    own boolean := TG_ARGV[1] = 'id';
BEGIN
    IF gone THEN rec := to_jsonb(OLD); ELSE rec := to_jsonb(NEW); END IF;
    target := (rec ->> TG_ARGV[1])::uuid;
    owner := (rec ->> 'user_id')::uuid;
    IF owner IS NULL THEN
        SELECT user_id INTO owner FROM posts WHERE id = target;
    END IF;
    IF owner IS NULL OR target IS NULL OR NOT EXISTS (SELECT 1 FROM sync_journals WHERE user_id = owner) THEN
        RETURN NULL;
    END IF;
    INSERT INTO sync_changes AS c (user_id, kind, row_id, xid, seq, deleted, changed_at, swept)
    VALUES (owner, TG_ARGV[0], target, pg_current_xact_id(), nextval('sync_changes_seq'), gone AND own,
            clock_timestamp(), coalesce(current_setting('postory.sweep', true), '') = 'on')
    ON CONFLICT (user_id, kind, row_id) DO UPDATE
        SET xid = EXCLUDED.xid, seq = nextval('sync_changes_seq'), changed_at = EXCLUDED.changed_at,
            swept = EXCLUDED.swept OR (c.swept AND gone),
            -- a part that goes with its post must not bring the post back
            deleted = CASE WHEN own THEN EXCLUDED.deleted ELSE c.deleted END;
    RETURN NULL;
END $$;

CREATE TABLE public.account_metric_days (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    social_connection_id uuid NOT NULL,
    day date NOT NULL,
    followers_count integer,
    following_count integer,
    posts_count integer,
    observed_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.agent_requests (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    session_id character varying(255) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    model character varying(100),
    status character varying(20) NOT NULL,
    error_message text,
    enriched boolean DEFAULT false NOT NULL,
    external_apis jsonb,
    network_versions integer DEFAULT 0 NOT NULL,
    task_id character varying(64),
    credits numeric(8,2),
    charges jsonb
);

CREATE TABLE public.ai_models (
    id integer NOT NULL,
    slug character varying(50) NOT NULL,
    name character varying(100) NOT NULL,
    description text,
    version character varying(50),
    is_disabled boolean DEFAULT false NOT NULL,
    provider character varying(50),
    api_name character varying(100),
    "order" integer NOT NULL,
    reasoning_effort character varying(16)
);

CREATE SEQUENCE public.ai_models_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.ai_models_id_seq OWNED BY public.ai_models.id;

CREATE TABLE public.api_keys (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    grant_id uuid NOT NULL,
    name character varying(80) NOT NULL,
    lookup_id character varying(16) NOT NULL,
    secret_hash character varying(64) NOT NULL,
    previous_secret_hash character varying(64),
    previous_valid_until timestamp with time zone,
    last_four character varying(4) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    rotated_at timestamp with time zone
);

CREATE TABLE public.assistant_edit_logs (
    request_id uuid NOT NULL,
    user_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    caller character varying(32) NOT NULL,
    ref_kind character varying(24),
    ref_id character varying(128),
    outcome character varying(24) NOT NULL,
    content_state character varying(16) NOT NULL,
    instruction text,
    selected_text text,
    post_before text,
    reply text,
    post_after text,
    truncated boolean DEFAULT false NOT NULL,
    CONSTRAINT ck_assistant_edit_logs_content_state CHECK (((content_state)::text = ANY ((ARRAY['held'::character varying, 'none'::character varying, 'expired'::character varying, 'deleted'::character varying])::text[])))
);

CREATE TABLE public.assistant_requests (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    model character varying(100),
    status character varying(20) NOT NULL,
    error_message text,
    credits numeric(6,2) DEFAULT 3.0 NOT NULL,
    generation_id uuid,
    kind character varying(20) DEFAULT 'post_assistant'::character varying NOT NULL
);

CREATE TABLE public.chat_attachments (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    session_id character varying(128),
    r2_key text NOT NULL,
    incoming_key text NOT NULL,
    public_url text NOT NULL,
    mime_type character varying(100) NOT NULL,
    file_size bigint NOT NULL,
    width integer,
    height integer,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    source_asset_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    sent_at timestamp with time zone,
    expires_at timestamp with time zone,
    original_etag character varying(128),
    original_size bigint,
    text_content text,
    page_count integer,
    file_name character varying(255)
);

CREATE TABLE public.chat_share_links (
    id uuid NOT NULL,
    token character varying(64) NOT NULL,
    user_id uuid NOT NULL,
    session_id character varying(128) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    revoked_at timestamp with time zone
);

CREATE TABLE public.cloud_links (
    user_id uuid NOT NULL,
    url text NOT NULL,
    key_encrypted text NOT NULL,
    from_env boolean DEFAULT false NOT NULL,
    use_ai boolean DEFAULT true NOT NULL,
    sync_content boolean DEFAULT true NOT NULL,
    state jsonb DEFAULT '{}'::jsonb NOT NULL,
    pull_cursor text,
    push_cursor text,
    linked_at timestamp with time zone DEFAULT now() NOT NULL,
    synced_at timestamp with time zone,
    next_at timestamp with time zone DEFAULT now() NOT NULL,
    error_code character varying(64),
    error_at timestamp with time zone
);

CREATE TABLE public.connection_publish_prefs (
    connection_id uuid NOT NULL,
    user_id uuid NOT NULL,
    finisher_enabled boolean DEFAULT false NOT NULL,
    finisher_text text,
    finisher_delay_seconds integer,
    finisher_min_parts integer DEFAULT 2 NOT NULL,
    default_settings jsonb DEFAULT '{}'::jsonb NOT NULL,
    slots jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    slots_enabled boolean DEFAULT true NOT NULL,
    CONSTRAINT ck_connection_publish_prefs_finisher_delay CHECK (((finisher_delay_seconds IS NULL) OR ((finisher_delay_seconds >= 60) AND (finisher_delay_seconds <= 7200)))),
    CONSTRAINT ck_connection_publish_prefs_finisher_min_parts CHECK ((finisher_min_parts >= 1))
);

CREATE TABLE public.elements (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    name character varying(80) NOT NULL,
    slug character varying(64) NOT NULL,
    text text DEFAULT ''::text NOT NULL,
    asset_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    "order" integer DEFAULT 0 NOT NULL,
    last_used_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    category character varying(16) DEFAULT 'other'::character varying NOT NULL,
    voice_id uuid,
    location_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    prop_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    CONSTRAINT ck_elements_category CHECK (((category)::text = ANY ((ARRAY['character'::character varying, 'prop'::character varying, 'location'::character varying, 'brand'::character varying, 'voice'::character varying, 'other'::character varying])::text[])))
);

CREATE TABLE public.email_log (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    email_type character varying(50) NOT NULL,
    sent_at timestamp with time zone DEFAULT now() NOT NULL,
    dedup_key character varying(255)
);

CREATE TABLE public.email_notification_preferences (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    welcome_enabled boolean NOT NULL,
    onboarding_nudge_enabled boolean NOT NULL,
    inactive_reminder_enabled boolean NOT NULL,
    re_engagement_enabled boolean NOT NULL,
    unsubscribe_token character varying(255) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    nudge_no_connector_enabled boolean DEFAULT true NOT NULL,
    first_post_win_enabled boolean DEFAULT true NOT NULL,
    onboarding_enabled boolean DEFAULT true NOT NULL,
    telegram_enabled boolean DEFAULT true NOT NULL,
    digest_enabled boolean DEFAULT true NOT NULL,
    alerts_enabled boolean DEFAULT true NOT NULL,
    news_enabled boolean DEFAULT true NOT NULL,
    product_alerts_enabled boolean DEFAULT true NOT NULL,
    retention_enabled boolean DEFAULT true NOT NULL
);

CREATE TABLE public.email_preference_changes (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    preference character varying(64) NOT NULL,
    old_enabled boolean,
    new_enabled boolean NOT NULL,
    source character varying(32) NOT NULL,
    reason character varying(64),
    provider_event_id character varying(255),
    policy_version character varying(32),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.email_suppression (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    email character varying(255) NOT NULL,
    reason character varying(32) NOT NULL,
    detail character varying(1000),
    sg_event_id character varying(100),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.feed_entries (
    id uuid NOT NULL,
    source_id uuid NOT NULL,
    guid_hash character varying(64) NOT NULL,
    guid text,
    title character varying(500),
    url text,
    summary text,
    published_at timestamp with time zone,
    status character varying(16) DEFAULT 'new'::character varying NOT NULL,
    error character varying(40),
    session_id character varying(64),
    task_id character varying(64),
    post_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone,
    CONSTRAINT ck_feed_entries_status CHECK (((status)::text = ANY ((ARRAY['new'::character varying, 'drafting'::character varying, 'drafted'::character varying, 'skipped'::character varying, 'failed'::character varying])::text[])))
);

CREATE TABLE public.feed_sources (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    url text NOT NULL,
    title character varying(300),
    site_url text,
    connection_ids jsonb NOT NULL,
    mode character varying(16) DEFAULT 'draft'::character varying NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    paused_reason character varying(16),
    paused_at timestamp with time zone,
    etag character varying(300),
    last_modified character varying(100),
    failure_count integer DEFAULT 0 NOT NULL,
    last_error character varying(40),
    last_polled_at timestamp with time zone,
    last_success_at timestamp with time zone,
    next_poll_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone,
    mcp_grant_id uuid,
    CONSTRAINT ck_feed_sources_mode CHECK (((mode)::text = ANY ((ARRAY['draft'::character varying, 'queue'::character varying, 'auto_publish'::character varying])::text[]))),
    CONSTRAINT ck_feed_sources_paused_reason CHECK (((paused_reason IS NULL) OR ((paused_reason)::text = ANY ((ARRAY['credits'::character varying, 'failing'::character varying, 'plan'::character varying])::text[]))))
);

CREATE TABLE public.image_generations (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    post_id uuid,
    segment_id uuid,
    prompt text NOT NULL,
    model character varying(80) NOT NULL,
    aspect character varying(8) NOT NULL,
    status character varying(16) NOT NULL,
    error_code character varying(32),
    price_credits numeric(10,2) NOT NULL,
    credits_charged numeric(10,2) DEFAULT 0 NOT NULL,
    provider_cost_usd numeric(12,6),
    media_id uuid,
    idempotency_key uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    target_segment_id uuid,
    "references" jsonb DEFAULT '[]'::jsonb NOT NULL,
    replace_media_id uuid,
    session_id character varying(128),
    chat_attachment_id uuid,
    replaced_photo_key character varying(12),
    resolution character varying(8),
    to_library boolean DEFAULT false NOT NULL,
    folder_id uuid,
    asset_id uuid,
    target_unplaced boolean DEFAULT false NOT NULL,
    sent_prompt text,
    generation_id uuid,
    sheet character varying(16),
    CONSTRAINT ck_image_generations_error_code CHECK ((((status)::text = 'failed'::text) = (error_code IS NOT NULL))),
    CONSTRAINT ck_image_generations_status CHECK (((status)::text = ANY ((ARRAY['queued'::character varying, 'running'::character varying, 'succeeded'::character varying, 'failed'::character varying])::text[])))
);

CREATE TABLE public.install_owner (
    id smallint NOT NULL,
    user_id uuid,
    claimed_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_install_owner_single CHECK ((id = 1))
);

CREATE TABLE public.languages (
    id integer NOT NULL,
    slug character varying(50) NOT NULL,
    name character varying(100) NOT NULL,
    "order" integer NOT NULL
);

CREATE SEQUENCE public.languages_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.languages_id_seq OWNED BY public.languages.id;

CREATE TABLE public.llm_provider_states (
    provider character varying(32) NOT NULL,
    empty_since timestamp with time zone,
    reason character varying(200),
    last_check_at timestamp with time zone,
    last_check_result character varying(200),
    next_check_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    last_check_by character varying(200),
    spent_keys jsonb DEFAULT '{}'::jsonb NOT NULL
);

CREATE TABLE public.mastodon_apps (
    id uuid NOT NULL,
    instance character varying(255) NOT NULL,
    redirect_uri text NOT NULL,
    client_id text NOT NULL,
    client_secret text NOT NULL,
    scopes text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.mcp_audit_events (
    id bigint NOT NULL,
    user_id uuid NOT NULL,
    grant_id uuid,
    client_id character varying(64),
    tool character varying(64) NOT NULL,
    tool_class character varying(16) NOT NULL,
    status character varying(16) NOT NULL,
    error_code character varying(48),
    args_summary jsonb,
    target_post_id uuid,
    target_publish_task_id uuid,
    target_scheduled_post_id uuid,
    latency_ms integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    transport character varying(8)
);

CREATE SEQUENCE public.mcp_audit_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.mcp_audit_events_id_seq OWNED BY public.mcp_audit_events.id;

CREATE TABLE public.mcp_call_logs (
    id bigint NOT NULL,
    user_id uuid NOT NULL,
    grant_id uuid,
    client_id character varying(64),
    client_name character varying(128),
    tool character varying(64) NOT NULL,
    status character varying(16) NOT NULL,
    error_code character varying(48),
    args jsonb,
    response_text text,
    truncated boolean DEFAULT false NOT NULL,
    latency_ms integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE SEQUENCE public.mcp_call_logs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.mcp_call_logs_id_seq OWNED BY public.mcp_call_logs.id;

CREATE TABLE public.mcp_oauth_clients (
    client_id character varying(64) NOT NULL,
    client_data jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_used_at timestamp with time zone
);

CREATE TABLE public.mcp_oauth_grants (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    client_id character varying(64) NOT NULL,
    scopes jsonb NOT NULL,
    token_version integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_used_at timestamp with time zone,
    last_used_tool character varying(64),
    revoked_at timestamp with time zone,
    revoked_reason character varying(32),
    paused_at timestamp with time zone,
    kind character varying(16) DEFAULT 'oauth'::character varying NOT NULL
);

CREATE TABLE public.mcp_oauth_refresh_tokens (
    token_hash character varying(64) NOT NULL,
    user_id uuid NOT NULL,
    client_id character varying(64) NOT NULL,
    scopes jsonb NOT NULL,
    token_version integer NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    revoked_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    grant_id uuid NOT NULL
);

CREATE TABLE public.media_assets (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    r2_key text NOT NULL,
    public_url text NOT NULL,
    media_type character varying(20) NOT NULL,
    mime_type character varying(100) NOT NULL,
    file_size bigint NOT NULL,
    file_name character varying(255) NOT NULL,
    width integer,
    height integer,
    duration_seconds double precision,
    frame_rate double precision,
    alt_text text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_used_at timestamp with time zone,
    deleted_at timestamp with time zone,
    status character varying(20) DEFAULT 'uploaded'::character varying NOT NULL,
    is_direct_upload boolean DEFAULT false NOT NULL,
    content_etag character varying(128),
    folder_id uuid,
    sort_rank integer,
    original_etag character varying(128),
    original_size bigint,
    keep_in_library boolean DEFAULT true NOT NULL,
    multipart_id text,
    upload_expires_at timestamp with time zone,
    source character varying(20) DEFAULT 'upload'::character varying NOT NULL
);

CREATE TABLE public.media_folders (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    parent_id uuid,
    name character varying(100) NOT NULL
);

CREATE TABLE public.media_object_retirements (
    r2_key text NOT NULL,
    legacy_asset_id uuid,
    verified_sha256 character varying(64),
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.media_video_notes (
    asset_id uuid NOT NULL,
    user_id uuid NOT NULL,
    status character varying(10) NOT NULL,
    claim_id uuid,
    claimed_at timestamp with time zone DEFAULT now() NOT NULL,
    seconds double precision,
    summary text DEFAULT ''::text NOT NULL,
    details text DEFAULT ''::text NOT NULL,
    on_screen_text text DEFAULT ''::text NOT NULL,
    transcript text DEFAULT ''::text NOT NULL,
    language character varying(16) DEFAULT ''::character varying NOT NULL,
    is_verbatim boolean DEFAULT true NOT NULL,
    error_code character varying(40),
    reader_version integer DEFAULT 1 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.modes (
    id integer NOT NULL,
    slug character varying(50) NOT NULL,
    name character varying(100) NOT NULL,
    description text,
    "order" integer NOT NULL,
    admin_only boolean DEFAULT false NOT NULL
);

CREATE SEQUENCE public.modes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.modes_id_seq OWNED BY public.modes.id;

CREATE TABLE public.notifications (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    type character varying(40) NOT NULL,
    title character varying(255) NOT NULL,
    body text,
    data jsonb,
    dedup_key character varying(120),
    read_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.platform_deletions (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    social_connection_id uuid,
    platform character varying(20) NOT NULL,
    post_id uuid NOT NULL,
    delivery_kind character varying(16) NOT NULL,
    delivery_id uuid NOT NULL,
    platform_post_id character varying(255) NOT NULL,
    part_index integer NOT NULL,
    status character varying(16) NOT NULL,
    failure_code character varying(40),
    last_error text,
    attempts integer DEFAULT 1 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    CONSTRAINT ck_platform_deletions_kind CHECK (((delivery_kind)::text = ANY ((ARRAY['scheduled'::character varying, 'direct'::character varying])::text[]))),
    CONSTRAINT ck_platform_deletions_status CHECK (((status)::text = ANY ((ARRAY['deleted'::character varying, 'already_gone'::character varying, 'failed'::character varying])::text[])))
);

CREATE TABLE public.post_generation_posts (
    id uuid NOT NULL,
    generation_id uuid NOT NULL,
    post_id uuid,
    kind character varying(8) NOT NULL,
    save_key character varying(200) NOT NULL,
    post_version character varying(64) NOT NULL,
    acts jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_post_generation_posts_kind CHECK (((kind)::text = ANY ((ARRAY['created'::character varying, 'updated'::character varying])::text[])))
);

CREATE TABLE public.post_generations (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    grant_id uuid,
    created_via character varying(16) NOT NULL,
    client_key character varying(128),
    payload_hash character varying(64) NOT NULL,
    session_id character varying(128),
    parent_id uuid,
    task_id character varying(64) NOT NULL,
    request jsonb DEFAULT '{}'::jsonb NOT NULL,
    status character varying(16) DEFAULT 'claimed'::character varying NOT NULL,
    refusal_code character varying(64),
    max_credits numeric(10,2),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    claimed_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    media jsonb,
    refusal jsonb,
    CONSTRAINT ck_post_generations_status CHECK (((status)::text = ANY ((ARRAY['claimed'::character varying, 'queued'::character varying, 'running'::character varying, 'succeeded'::character varying, 'partial'::character varying, 'needs_input'::character varying, 'failed'::character varying])::text[])))
);

CREATE TABLE public.post_label_links (
    post_id uuid NOT NULL,
    label_id uuid NOT NULL
);

CREATE TABLE public.post_labels (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    name character varying(40) NOT NULL,
    color character varying(16) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.post_media (
    id uuid NOT NULL,
    post_id uuid NOT NULL,
    user_id uuid NOT NULL,
    r2_key text NOT NULL,
    public_url text NOT NULL,
    media_type character varying(20) NOT NULL,
    mime_type character varying(100) NOT NULL,
    file_size bigint NOT NULL,
    file_name character varying(255) NOT NULL,
    status character varying(20) NOT NULL,
    "position" integer NOT NULL,
    uploaded_at timestamp with time zone,
    expires_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    segment_id uuid,
    duration_seconds double precision,
    width integer,
    height integer,
    frame_rate double precision,
    alt_text text,
    asset_id uuid,
    copied_from_id uuid,
    removed_reason character varying(20),
    unplaced boolean DEFAULT false NOT NULL
);

CREATE TABLE public.post_metric_days (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    social_connection_id uuid NOT NULL,
    stream character varying(8) NOT NULL,
    platform_post_id character varying(100) NOT NULL,
    day date NOT NULL,
    posted_at timestamp with time zone,
    likes integer,
    reposts integer,
    replies integer,
    quotes integer,
    views integer,
    observed_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.post_plug_runs (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    post_id uuid NOT NULL,
    social_connection_id uuid NOT NULL,
    scheduled_post_id uuid,
    publish_task_id uuid,
    platform character varying(20) NOT NULL,
    root_post_id character varying(255) NOT NULL,
    root_cid character varying(255),
    started_at timestamp with time zone NOT NULL,
    deadline_at timestamp with time zone NOT NULL,
    next_check_at timestamp with time zone,
    checks integer DEFAULT 0 NOT NULL,
    last_likes integer,
    last_checked_at timestamp with time zone,
    claimed_at timestamp with time zone,
    status character varying(16) DEFAULT 'watching'::character varying NOT NULL,
    threshold_reached_at timestamp with time zone,
    likes_at_fire integer,
    reply_status character varying(16) DEFAULT 'none'::character varying NOT NULL,
    reply_attempts integer DEFAULT 0 NOT NULL,
    reply_sent_at timestamp with time zone,
    reply_platform_post_id character varying(255),
    reply_url text,
    reply_error text,
    repost_status character varying(16) DEFAULT 'none'::character varying NOT NULL,
    repost_attempts integer DEFAULT 0 NOT NULL,
    repost_platform_id character varying(255),
    repost_error text,
    error_code character varying(40),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_post_plug_runs_one_delivery CHECK (((scheduled_post_id IS NULL) <> (publish_task_id IS NULL))),
    CONSTRAINT ck_post_plug_runs_reply_status CHECK (((reply_status)::text = ANY ((ARRAY['none'::character varying, 'pending'::character varying, 'sending'::character varying, 'done'::character varying, 'failed'::character varying, 'unknown'::character varying])::text[]))),
    CONSTRAINT ck_post_plug_runs_repost_status CHECK (((repost_status)::text = ANY ((ARRAY['none'::character varying, 'pending'::character varying, 'sending'::character varying, 'done'::character varying, 'failed'::character varying, 'unknown'::character varying])::text[]))),
    CONSTRAINT ck_post_plug_runs_status CHECK (((status)::text = ANY ((ARRAY['watching'::character varying, 'firing'::character varying, 'fired'::character varying, 'not_reached'::character varying, 'failed'::character varying, 'canceled'::character varying])::text[])))
);

CREATE TABLE public.post_review_comments (
    id uuid NOT NULL,
    request_id uuid NOT NULL,
    account_ref character varying(16),
    author_name character varying(80),
    body text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.post_review_requests (
    id uuid NOT NULL,
    post_id uuid NOT NULL,
    created_by uuid NOT NULL,
    token character varying(64) NOT NULL,
    snapshot jsonb NOT NULL,
    fingerprint character varying(64) NOT NULL,
    status character varying(20) DEFAULT 'waiting'::character varying NOT NULL,
    decided_at timestamp with time zone,
    expires_at timestamp with time zone NOT NULL,
    revoked_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.post_segments (
    id uuid NOT NULL,
    post_id uuid NOT NULL,
    user_id uuid NOT NULL,
    "position" integer NOT NULL,
    content text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    delay_seconds integer,
    CONSTRAINT ck_post_segments_delay_seconds CHECK (((delay_seconds IS NULL) OR ((delay_seconds >= 60) AND (delay_seconds <= 7200))))
);

CREATE TABLE public.post_sets (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    name character varying(40) NOT NULL,
    content jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.post_share_links (
    id uuid NOT NULL,
    token character varying(64) NOT NULL,
    post_id uuid NOT NULL,
    created_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    revoked_at timestamp with time zone
);

CREATE TABLE public.post_styles (
    id integer NOT NULL,
    slug character varying(50) NOT NULL,
    name character varying(100) NOT NULL,
    description text,
    "order" integer NOT NULL
);

CREATE SEQUENCE public.post_styles_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.post_styles_id_seq OWNED BY public.post_styles.id;

CREATE TABLE public.posts (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    content text NOT NULL,
    status character varying(20) NOT NULL,
    model character varying(100),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    social_connection_id uuid,
    topic_tag character varying(50),
    community_id character varying(50),
    share_with_followers boolean DEFAULT true NOT NULL,
    per_connection_settings jsonb DEFAULT '{}'::jsonb NOT NULL,
    is_thread boolean DEFAULT false NOT NULL,
    is_ghost boolean DEFAULT false NOT NULL,
    event_date timestamp with time zone DEFAULT now() NOT NULL,
    source_post_id uuid,
    source_type character varying(20),
    media_fee_charged_at timestamp with time zone,
    created_via character varying(16),
    idempotency_key uuid,
    mcp_grant_id uuid,
    reply_to_platform_post_id character varying(100),
    reply_to_author_username character varying(255),
    reply_to_text text,
    studio_edit_revision uuid,
    first_comment text,
    first_comment_delay_seconds integer,
    repeat_interval character varying(8),
    repeat_until timestamp with time zone,
    repeat_last_spawned_at timestamp with time zone,
    repeat_source_id uuid,
    repeat_occurrence_at timestamp with time zone,
    plug_min_likes integer,
    plug_window_minutes integer,
    plug_reply text,
    plug_repost boolean DEFAULT false NOT NULL,
    repeat_mcp_grant_id uuid,
    plug_mcp_grant_id uuid,
    main_account_gone boolean DEFAULT false NOT NULL,
    CONSTRAINT ck_posts_first_comment_delay_seconds CHECK (((first_comment_delay_seconds IS NULL) OR ((first_comment_delay_seconds >= 60) AND (first_comment_delay_seconds <= 7200)))),
    CONSTRAINT ck_posts_plug_min_likes CHECK (((plug_min_likes IS NULL) OR ((plug_min_likes >= 1) AND (plug_min_likes <= 100000)))),
    CONSTRAINT ck_posts_plug_window_minutes CHECK (((plug_window_minutes IS NULL) OR ((plug_window_minutes >= 60) AND (plug_window_minutes <= 10080)))),
    CONSTRAINT ck_posts_repeat_interval CHECK (((repeat_interval IS NULL) OR ((repeat_interval)::text = ANY ((ARRAY['1d'::character varying, '3d'::character varying, '1w'::character varying, '2w'::character varying, '1m'::character varying])::text[]))))
);

CREATE TABLE public.publish_tasks (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    post_id uuid NOT NULL,
    social_connection_id uuid,
    platform character varying(20) NOT NULL,
    status character varying(20) DEFAULT 'pending'::character varying NOT NULL,
    celery_task_id character varying(255),
    last_error text,
    completed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    batch_id uuid,
    platform_post_id character varying(255),
    platform_post_url text,
    dismissed_at timestamp with time zone,
    resolved_parts jsonb,
    platform_post_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    published_part_count integer DEFAULT 0 NOT NULL,
    created_via character varying(16),
    idempotency_key uuid,
    mcp_grant_id uuid,
    attempt_started_at timestamp with time zone DEFAULT now() NOT NULL,
    confirmed_settings jsonb,
    mcp_grant_token_version integer,
    failure_code character varying(40),
    media_reason character varying(40),
    next_part_at timestamp with time zone,
    continuation_claimed_at timestamp with time zone,
    continuation_attempts integer DEFAULT 0 NOT NULL,
    cancel_requested_at timestamp with time zone,
    attempted_at timestamp with time zone DEFAULT now()
);

CREATE TABLE public.scheduled_posts (
    id uuid NOT NULL,
    post_id uuid NOT NULL,
    social_connection_id uuid NOT NULL,
    user_id uuid NOT NULL,
    scheduled_at timestamp with time zone NOT NULL,
    status character varying(20) NOT NULL,
    retry_count integer NOT NULL,
    last_error text,
    published_at timestamp with time zone,
    platform_post_id character varying(255),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    next_retry_at timestamp with time zone,
    platform_post_url text,
    cancel_requested_at timestamp with time zone,
    platform_post_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    published_part_count integer DEFAULT 0 NOT NULL,
    mode character varying(20) DEFAULT 'auto'::character varying NOT NULL,
    resolved_parts jsonb,
    created_via character varying(16),
    mcp_grant_id uuid,
    parts_confirmed_at timestamp with time zone,
    idempotency_key uuid,
    confirmed_settings jsonb,
    mcp_grant_token_version integer,
    failure_code character varying(40),
    media_reason character varying(40),
    next_part_at timestamp with time zone,
    continuation_claimed_at timestamp with time zone,
    continuation_attempts integer DEFAULT 0 NOT NULL,
    attempted_at timestamp with time zone
);

CREATE TABLE public.skills (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    name character varying(80) NOT NULL,
    slug character varying(64) NOT NULL,
    description character varying(300) NOT NULL,
    instructions text NOT NULL,
    kind character varying(16) DEFAULT 'general'::character varying NOT NULL,
    auto_apply boolean DEFAULT true NOT NULL,
    "order" integer DEFAULT 0 NOT NULL,
    last_used_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    is_default boolean DEFAULT false NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    cover_asset_id uuid,
    always boolean DEFAULT false NOT NULL,
    customized boolean DEFAULT false NOT NULL
);

CREATE TABLE public.social_connections (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    platform character varying(50) NOT NULL,
    platform_user_id character varying(255),
    platform_username character varying(255),
    platform_avatar_url text,
    access_token text,
    token_expires_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    bio text,
    last_posts json,
    processing_status character varying(20),
    processing_error text,
    bio_override text,
    bio_auto_enabled boolean DEFAULT true NOT NULL,
    writer_instructions text,
    enriched_bio text,
    refresh_token text,
    verified_type character varying(20),
    token_status character varying(20) DEFAULT 'valid'::character varying,
    voice_matching_enabled boolean DEFAULT true NOT NULL,
    posts_fetched_count integer,
    processing_stage character varying(30),
    new_posts_trained integer,
    linkedin_public_id character varying(255),
    tz character varying(64),
    platform_display_name character varying(255),
    is_plan_paused boolean DEFAULT false NOT NULL,
    last_replies json,
    replies_fetched_count integer,
    last_reply_daily_counts json,
    last_reply_daily_counts_at timestamp with time zone,
    followers_count integer,
    following_count integer,
    tweet_count integer,
    profile_refreshed_at timestamp with time zone,
    reply_permission boolean,
    auth_version character varying(20),
    platform_auth_meta text,
    ownership_exempt boolean DEFAULT false NOT NULL,
    token_refreshed_at timestamp with time zone,
    audit_auto_enabled boolean DEFAULT false NOT NULL,
    audit_auto_interval_days integer DEFAULT 3 NOT NULL,
    audit_auto_next_run_at timestamp with time zone,
    voice_refreshed_at timestamp with time zone,
    processing_error_code character varying(200),
    posting_language character varying(64),
    posting_language_at timestamp with time zone,
    subscription_type character varying(20),
    granted_scopes text,
    voice_profile json,
    voice_profile_override text,
    voice_profile_auto boolean DEFAULT true NOT NULL,
    posting_language_source character varying(16),
    paused_at timestamp with time zone
);

CREATE TABLE public.social_media_platforms (
    id integer NOT NULL,
    slug character varying(50) NOT NULL,
    name character varying(100) NOT NULL,
    description text,
    "order" integer NOT NULL
);

CREATE SEQUENCE public.social_media_platforms_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.social_media_platforms_id_seq OWNED BY public.social_media_platforms.id;

CREATE TABLE public.studio_deletions (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    kind character varying(16) NOT NULL,
    object_id character varying(128) NOT NULL,
    surface character varying(16),
    created_at timestamp with time zone NOT NULL,
    last_activity_at timestamp with time zone NOT NULL,
    deleted_at timestamp with time zone DEFAULT now() NOT NULL,
    user_turns integer NOT NULL,
    has_first_message boolean NOT NULL,
    run_count integer NOT NULL,
    CONSTRAINT ck_studio_deletions_counts CHECK (((user_turns >= 0) AND (run_count >= 0))),
    CONSTRAINT ck_studio_deletions_kind CHECK (((kind)::text = ANY ((ARRAY['ai'::character varying, 'formatter'::character varying])::text[]))),
    CONSTRAINT ck_studio_deletions_surface CHECK (((surface IS NULL) OR ((surface)::text = ANY ((ARRAY['posts'::character varying, 'assistant'::character varying])::text[]))))
);

CREATE TABLE public.sync_aliases (
    user_id uuid NOT NULL,
    kind character varying(16) NOT NULL,
    local_id uuid NOT NULL,
    remote_id uuid,
    local_rev character varying(64),
    remote_rev character varying(64),
    deliveries jsonb DEFAULT '{}'::jsonb NOT NULL,
    error_code character varying(64),
    error_message text,
    tries integer DEFAULT 0 NOT NULL,
    retry_at timestamp with time zone
);

CREATE TABLE public.sync_changes (
    user_id uuid NOT NULL,
    kind character varying(16) NOT NULL,
    row_id uuid NOT NULL,
    xid xid8 NOT NULL,
    seq bigint NOT NULL,
    deleted boolean DEFAULT false NOT NULL,
    changed_at timestamp with time zone DEFAULT now() NOT NULL,
    swept boolean DEFAULT false NOT NULL
);

CREATE SEQUENCE public.sync_changes_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

CREATE TABLE public.sync_journals (
    user_id uuid NOT NULL,
    started_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.task_heartbeats (
    task_name character varying(120) NOT NULL,
    last_fired_at timestamp with time zone NOT NULL,
    last_ok_at timestamp with time zone,
    runs bigint DEFAULT 0 NOT NULL,
    last_error character varying(500)
);

CREATE TABLE public.telegram_connections (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    chat_id bigint NOT NULL,
    tg_user_id bigint NOT NULL,
    tg_username character varying(64),
    tg_first_name character varying(120),
    is_active boolean DEFAULT true NOT NULL,
    connected_at timestamp with time zone DEFAULT now() NOT NULL,
    disconnected_at timestamp with time zone,
    last_sent_at timestamp with time zone,
    last_error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.telegram_link_tokens (
    token character varying(64) NOT NULL,
    user_id uuid NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    used_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.tool_connections (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    provider_slug character varying(32) NOT NULL,
    name character varying(80) NOT NULL,
    server_url character varying(2048) NOT NULL,
    status character varying(16) DEFAULT 'connected'::character varying NOT NULL,
    is_enabled boolean DEFAULT true NOT NULL,
    auth_kind character varying(16) NOT NULL,
    client_id character varying(2048),
    client_secret text,
    registration_method character varying(8),
    access_token text,
    refresh_token text,
    api_key text,
    expires_at timestamp with time zone,
    scopes character varying(2048),
    oauth_meta jsonb DEFAULT '{}'::jsonb NOT NULL,
    tools_snapshot jsonb DEFAULT '[]'::jsonb NOT NULL,
    pending_snapshot jsonb,
    tools_checked_at timestamp with time zone,
    last_error_code character varying(64),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    identity character varying(64),
    chat_slug character varying(64) NOT NULL
);

CREATE TABLE public.tool_connector_calls (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    connection_id uuid,
    connection_name character varying(80),
    call_id uuid,
    session_id character varying(128),
    turn_id character varying(128),
    tool character varying(128) NOT NULL,
    kind character varying(8) NOT NULL,
    decision character varying(16) NOT NULL,
    status character varying(16) NOT NULL,
    duration_ms integer,
    result_size integer,
    error_code character varying(64),
    args_json jsonb,
    result_json jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    args_hash character varying(64)
);

CREATE TABLE public.tool_connector_events (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    connection_id uuid,
    kind character varying(32) NOT NULL,
    detail character varying(255),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    connection_name character varying(80)
);

CREATE TABLE public.tool_connector_oauth_clients (
    id uuid NOT NULL,
    issuer character varying(2048) NOT NULL,
    redirect_uri character varying(2048) NOT NULL,
    client_id character varying(2048) NOT NULL,
    client_secret text,
    registration_method character varying(8) NOT NULL,
    token_endpoint_auth_method character varying(32) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.tool_connector_pending_calls (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    connection_identity character varying(64),
    session_id character varying(128) NOT NULL,
    origin_turn_id character varying(128) NOT NULL,
    origin_call_id uuid NOT NULL,
    tool character varying(128) NOT NULL,
    tool_hash character varying(64) NOT NULL,
    args_json jsonb NOT NULL,
    args_hash character varying(64) NOT NULL,
    status character varying(16) DEFAULT 'pending'::character varying NOT NULL,
    exec_call_id uuid,
    approval_turn_id character varying(128),
    outcome_json jsonb,
    expires_at timestamp with time zone NOT NULL,
    decided_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.users (
    id uuid NOT NULL,
    email character varying(255) NOT NULL,
    name character varying(255),
    avatar_url text,
    password_hash character varying(255),
    google_id character varying(255),
    is_email_verified boolean NOT NULL,
    email_verification_token character varying(255),
    password_reset_token character varying(255),
    password_reset_expires timestamp with time zone,
    is_admin boolean NOT NULL,
    agent_preferences json,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    status character varying(20) NOT NULL,
    status_reason text,
    last_login_at timestamp with time zone,
    onboarding_checklist json,
    onboarding_completed_at timestamp with time zone,
    profile_audit_monthly_limit integer,
    planner_preferences json,
    plan character varying(20) DEFAULT 'free'::character varying NOT NULL,
    plan_started_at timestamp with time zone,
    plan_source character varying(20) DEFAULT 'system'::character varying NOT NULL,
    stripe_customer_id character varying(255),
    stripe_subscription_id character varying(255),
    subscription_status character varying(30),
    current_period_end timestamp with time zone,
    cancel_at_period_end boolean DEFAULT false NOT NULL,
    scheduled_plan character varying(20),
    scheduled_change_at timestamp with time zone,
    subscription_paused boolean DEFAULT false NOT NULL,
    plan_expires_at timestamp with time zone,
    subscription_synced_at timestamp with time zone,
    token_version integer DEFAULT 0 NOT NULL,
    past_due_since timestamp with time zone,
    dunning_stage integer DEFAULT 0 NOT NULL,
    email_verification_expires timestamp with time zone,
    signup_source character varying(64),
    registration_event_pending boolean DEFAULT false NOT NULL,
    x_user_id character varying(64),
    x_username character varying(255),
    trial_used_at timestamp with time zone,
    grace_deadline timestamp with time zone,
    subscription_checkout_session_id character varying(255),
    subscription_checkout_expires_at timestamp with time zone,
    is_test_user boolean DEFAULT false NOT NULL,
    mcp_writes_paused_at timestamp with time zone,
    mcp_require_browser_approval boolean DEFAULT false NOT NULL,
    email_verified_at timestamp with time zone,
    attribution jsonb,
    mcp_default_connection_id uuid,
    is_app_reviewer boolean DEFAULT false NOT NULL,
    media_retention_days integer DEFAULT 30 NOT NULL,
    skills_seeded_at timestamp with time zone,
    media_draft_retention_days integer DEFAULT 90 NOT NULL,
    media_draft_retention_from timestamp with time zone DEFAULT now() NOT NULL,
    media_library_retention_days integer DEFAULT 0 NOT NULL,
    media_default_folder_id uuid,
    skill_defaults_version character varying(16),
    payg_access boolean DEFAULT false NOT NULL,
    credit_period_end timestamp with time zone,
    subscription_plan character varying(20),
    subscription_paid_at timestamp with time zone,
    trial_refusal character varying(20),
    gift_plan_at timestamp with time zone,
    discount_percent integer,
    discount_ends_at timestamp with time zone,
    locale character varying(8),
    admitted_unconfirmed boolean DEFAULT false NOT NULL
);

CREATE TABLE public.video_generations (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    status character varying(16) NOT NULL,
    error_code character varying(32),
    model character varying(80) NOT NULL,
    template_id character varying(40),
    prompt text DEFAULT ''::text NOT NULL,
    sent_prompt text,
    aspect character varying(8) NOT NULL,
    duration_s integer NOT NULL,
    resolution character varying(8) NOT NULL,
    sound boolean DEFAULT false NOT NULL,
    start_ref jsonb,
    end_ref jsonb,
    target character varying(16) NOT NULL,
    post_id uuid,
    segment_id uuid,
    target_unplaced boolean DEFAULT false NOT NULL,
    session_id character varying(128),
    folder_id uuid,
    replace_media_id uuid,
    price_credits numeric(10,2) NOT NULL,
    credits_charged numeric(10,2) DEFAULT 0 NOT NULL,
    provider_cost_usd numeric(12,6),
    provider_job_id character varying(128),
    submitted_at timestamp with time zone,
    finalize_claimed_at timestamp with time zone,
    stored_media_id uuid,
    stored_asset_id uuid,
    stored_attachment_id uuid,
    media_id uuid,
    asset_id uuid,
    chat_attachment_id uuid,
    idempotency_key uuid NOT NULL,
    source character varying(16),
    offer_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    target_segment_id uuid,
    placed boolean,
    place_reason character varying(32),
    skills jsonb,
    reference_videos jsonb,
    reference_photos jsonb,
    reference_audios jsonb,
    continue_ref jsonb,
    part_job_ids text,
    CONSTRAINT ck_video_generations_chat_session CHECK ((((target)::text <> 'chat'::text) OR (session_id IS NOT NULL))),
    CONSTRAINT ck_video_generations_error_code CHECK ((((status)::text = 'failed'::text) = (error_code IS NOT NULL))),
    CONSTRAINT ck_video_generations_replace_post CHECK (((replace_media_id IS NULL) OR ((target)::text = 'post'::text))),
    CONSTRAINT ck_video_generations_status CHECK (((status)::text = ANY ((ARRAY['queued'::character varying, 'running'::character varying, 'finalizing'::character varying, 'succeeded'::character varying, 'failed'::character varying])::text[]))),
    CONSTRAINT ck_video_generations_target CHECK (((target)::text = ANY ((ARRAY['library'::character varying, 'post'::character varying, 'chat'::character varying])::text[])))
);

CREATE TABLE public.webhook_deliveries (
    id uuid NOT NULL,
    event_id uuid NOT NULL,
    endpoint_id uuid NOT NULL,
    status character varying(16) DEFAULT 'pending'::character varying NOT NULL,
    attempt integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone,
    last_status_code integer,
    last_error character varying(32),
    response_ms integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_attempt_at timestamp with time zone,
    delivered_at timestamp with time zone
);

CREATE TABLE public.webhook_endpoints (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    name character varying(80) NOT NULL,
    url text NOT NULL,
    secret text NOT NULL,
    events jsonb NOT NULL,
    connection_ids jsonb,
    is_enabled boolean DEFAULT true NOT NULL,
    disabled_reason character varying(16),
    consecutive_failures integer DEFAULT 0 NOT NULL,
    created_via character varying(8) DEFAULT 'web'::character varying NOT NULL,
    mcp_grant_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone,
    last_success_at timestamp with time zone,
    last_failure_at timestamp with time zone
);

CREATE TABLE public.webhook_events (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    type character varying(32) NOT NULL,
    dedupe_key character varying(200) NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.x_import_runs (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    social_connection_id uuid,
    requested_posts integer NOT NULL,
    requested_replies integer NOT NULL,
    status character varying(16) DEFAULT 'pending'::character varying NOT NULL,
    progress_step character varying(64),
    progress_pct integer DEFAULT 0 NOT NULL,
    imported_posts integer DEFAULT 0 NOT NULL,
    imported_replies integer DEFAULT 0 NOT NULL,
    skipped_reply_to_reply integer DEFAULT 0 NOT NULL,
    skipped_stub_parent integer DEFAULT 0 NOT NULL,
    skipped_duplicates integer DEFAULT 0 NOT NULL,
    error_code character varying(64),
    error_message text,
    celery_task_id character varying(128),
    result_json jsonb,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    rewrite_existing boolean DEFAULT false NOT NULL,
    purge_posts boolean DEFAULT false NOT NULL,
    purge_replies boolean DEFAULT false NOT NULL,
    kind character varying(16) DEFAULT 'import'::character varying NOT NULL,
    trigger character varying(16) DEFAULT 'user'::character varying NOT NULL,
    mode character varying(16),
    source_id uuid,
    initiated_by_user_id uuid,
    credit_budget numeric(10,2) DEFAULT '0'::numeric NOT NULL,
    credits_charged numeric(10,2) DEFAULT '0'::numeric NOT NULL,
    new_posts integer DEFAULT 0 NOT NULL,
    new_replies integer DEFAULT 0 NOT NULL,
    pages_posts integer DEFAULT 0 NOT NULL,
    pages_replies integer DEFAULT 0 NOT NULL,
    cancel_requested boolean DEFAULT false NOT NULL,
    heartbeat_at timestamp with time zone,
    idempotency_key uuid,
    requested_received_replies integer DEFAULT 0 NOT NULL,
    new_received_replies integer DEFAULT 0 NOT NULL,
    pages_received_replies integer DEFAULT 0 NOT NULL,
    CONSTRAINT ck_x_import_runs_charge_le_budget CHECK ((credits_charged <= credit_budget))
);

CREATE TABLE public.x_imported_posts (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    social_connection_id uuid NOT NULL,
    import_run_id uuid,
    platform_post_id character varying(100) NOT NULL,
    text text,
    posted_at timestamp with time zone,
    likes integer DEFAULT 0 NOT NULL,
    reposts integer DEFAULT 0 NOT NULL,
    replies integer DEFAULT 0 NOT NULL,
    quotes integer DEFAULT 0 NOT NULL,
    views integer DEFAULT 0 NOT NULL,
    media_type character varying(20) DEFAULT 'TEXT'::character varying NOT NULL,
    media_urls jsonb,
    is_quote_post boolean DEFAULT false NOT NULL,
    permalink text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    video_urls jsonb,
    provisional boolean DEFAULT false NOT NULL
);

CREATE TABLE public.x_imported_replies (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    social_connection_id uuid NOT NULL,
    import_run_id uuid,
    platform_post_id character varying(100) NOT NULL,
    text text,
    posted_at timestamp with time zone,
    likes integer DEFAULT 0 NOT NULL,
    reposts integer DEFAULT 0 NOT NULL,
    replies integer DEFAULT 0 NOT NULL,
    quotes integer DEFAULT 0 NOT NULL,
    views integer DEFAULT 0 NOT NULL,
    media_type character varying(20) DEFAULT 'TEXT'::character varying NOT NULL,
    media_urls jsonb,
    is_quote_post boolean DEFAULT false NOT NULL,
    permalink text,
    parent_post_id character varying(100) NOT NULL,
    parent_text text,
    parent_author_username character varying(255),
    parent_author_display_name character varying(255),
    parent_author_avatar_url text,
    parent_posted_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    video_urls jsonb,
    is_nested boolean DEFAULT false NOT NULL,
    is_self_thread boolean DEFAULT false NOT NULL,
    provisional boolean DEFAULT false NOT NULL
);

CREATE TABLE public.x_received_replies (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    social_connection_id uuid NOT NULL,
    import_run_id uuid,
    platform_post_id character varying(100) NOT NULL,
    conversation_id character varying(100),
    parent_post_id character varying(100) NOT NULL,
    parent_kind character varying(8) DEFAULT 'post'::character varying NOT NULL,
    parent_text text,
    parent_posted_at timestamp with time zone,
    root_is_mine boolean DEFAULT false NOT NULL,
    author_id character varying(100),
    author_username character varying(255),
    author_display_name character varying(255),
    author_avatar_url text,
    author_followers integer,
    author_verified boolean DEFAULT false NOT NULL,
    text text,
    lang character varying(16),
    posted_at timestamp with time zone NOT NULL,
    likes integer DEFAULT 0 NOT NULL,
    reposts integer DEFAULT 0 NOT NULL,
    replies integer DEFAULT 0 NOT NULL,
    quotes integer DEFAULT 0 NOT NULL,
    views integer DEFAULT 0 NOT NULL,
    media_type character varying(20) DEFAULT 'TEXT'::character varying NOT NULL,
    media_urls jsonb,
    is_quote_post boolean DEFAULT false NOT NULL,
    permalink text,
    context jsonb,
    section character varying(32),
    answered_reply_id character varying(100),
    answered_at timestamp with time zone,
    unavailable_at timestamp with time zone,
    first_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    last_seen_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_x_received_replies_parent_kind CHECK (((parent_kind)::text = ANY ((ARRAY['post'::character varying, 'reply'::character varying])::text[])))
);

CREATE TABLE public.x_reply_anchors (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    social_connection_id uuid NOT NULL,
    tweet_id character varying(100) NOT NULL,
    kind character varying(8) NOT NULL,
    conversation_id character varying(100),
    tweet_posted_at timestamp with time zone,
    observed_reply_count integer,
    walked_reply_count integer DEFAULT 0 NOT NULL,
    last_observed_at timestamp with time zone,
    last_walked_at timestamp with time zone,
    last_walk_status character varying(16),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    resume_cursor text,
    walk_failures smallint DEFAULT '0'::smallint NOT NULL,
    observed_at_cap integer,
    CONSTRAINT ck_x_reply_anchors_kind CHECK (((kind)::text = ANY ((ARRAY['post'::character varying, 'reply'::character varying])::text[])))
);

ALTER TABLE ONLY public.ai_models ALTER COLUMN id SET DEFAULT nextval('public.ai_models_id_seq'::regclass);

ALTER TABLE ONLY public.languages ALTER COLUMN id SET DEFAULT nextval('public.languages_id_seq'::regclass);

ALTER TABLE ONLY public.mcp_audit_events ALTER COLUMN id SET DEFAULT nextval('public.mcp_audit_events_id_seq'::regclass);

ALTER TABLE ONLY public.mcp_call_logs ALTER COLUMN id SET DEFAULT nextval('public.mcp_call_logs_id_seq'::regclass);

ALTER TABLE ONLY public.modes ALTER COLUMN id SET DEFAULT nextval('public.modes_id_seq'::regclass);

ALTER TABLE ONLY public.post_styles ALTER COLUMN id SET DEFAULT nextval('public.post_styles_id_seq'::regclass);

ALTER TABLE ONLY public.social_media_platforms ALTER COLUMN id SET DEFAULT nextval('public.social_media_platforms_id_seq'::regclass);

ALTER TABLE ONLY public.account_metric_days
    ADD CONSTRAINT account_metric_days_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.agent_requests
    ADD CONSTRAINT agent_requests_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.ai_models
    ADD CONSTRAINT ai_models_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT api_keys_grant_id_key UNIQUE (grant_id);

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT api_keys_lookup_id_key UNIQUE (lookup_id);

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT api_keys_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.assistant_edit_logs
    ADD CONSTRAINT assistant_edit_logs_pkey PRIMARY KEY (request_id);

ALTER TABLE ONLY public.assistant_requests
    ADD CONSTRAINT assistant_requests_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.chat_attachments
    ADD CONSTRAINT chat_attachments_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.chat_share_links
    ADD CONSTRAINT chat_share_links_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.chat_share_links
    ADD CONSTRAINT chat_share_links_token_key UNIQUE (token);

ALTER TABLE ONLY public.cloud_links
    ADD CONSTRAINT cloud_links_pkey PRIMARY KEY (user_id);

ALTER TABLE ONLY public.connection_publish_prefs
    ADD CONSTRAINT connection_publish_prefs_pkey PRIMARY KEY (connection_id);

ALTER TABLE ONLY public.posts
    ADD CONSTRAINT drafts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.elements
    ADD CONSTRAINT elements_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.email_log
    ADD CONSTRAINT email_log_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.email_notification_preferences
    ADD CONSTRAINT email_notification_preferences_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.email_notification_preferences
    ADD CONSTRAINT email_notification_preferences_unsubscribe_token_key UNIQUE (unsubscribe_token);

ALTER TABLE ONLY public.email_preference_changes
    ADD CONSTRAINT email_preference_changes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.email_suppression
    ADD CONSTRAINT email_suppression_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.feed_entries
    ADD CONSTRAINT feed_entries_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.feed_sources
    ADD CONSTRAINT feed_sources_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.image_generations
    ADD CONSTRAINT image_generations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.install_owner
    ADD CONSTRAINT install_owner_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.languages
    ADD CONSTRAINT languages_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.llm_provider_states
    ADD CONSTRAINT llm_provider_states_pkey PRIMARY KEY (provider);

ALTER TABLE ONLY public.mastodon_apps
    ADD CONSTRAINT mastodon_apps_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.mcp_audit_events
    ADD CONSTRAINT mcp_audit_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.mcp_call_logs
    ADD CONSTRAINT mcp_call_logs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.mcp_oauth_clients
    ADD CONSTRAINT mcp_oauth_clients_pkey PRIMARY KEY (client_id);

ALTER TABLE ONLY public.mcp_oauth_grants
    ADD CONSTRAINT mcp_oauth_grants_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.mcp_oauth_refresh_tokens
    ADD CONSTRAINT mcp_oauth_refresh_tokens_pkey PRIMARY KEY (token_hash);

ALTER TABLE ONLY public.media_assets
    ADD CONSTRAINT media_assets_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.media_folders
    ADD CONSTRAINT media_folders_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.media_object_retirements
    ADD CONSTRAINT media_object_retirements_pkey PRIMARY KEY (r2_key);

ALTER TABLE ONLY public.media_video_notes
    ADD CONSTRAINT media_video_notes_pkey PRIMARY KEY (asset_id);

ALTER TABLE ONLY public.modes
    ADD CONSTRAINT modes_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.task_heartbeats
    ADD CONSTRAINT pk_task_heartbeats PRIMARY KEY (task_name);

ALTER TABLE ONLY public.platform_deletions
    ADD CONSTRAINT platform_deletions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.post_generation_posts
    ADD CONSTRAINT post_generation_posts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.post_generations
    ADD CONSTRAINT post_generations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.post_label_links
    ADD CONSTRAINT post_label_links_pkey PRIMARY KEY (post_id, label_id);

ALTER TABLE ONLY public.post_labels
    ADD CONSTRAINT post_labels_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.post_media
    ADD CONSTRAINT post_media_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.post_metric_days
    ADD CONSTRAINT post_metric_days_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.post_plug_runs
    ADD CONSTRAINT post_plug_runs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.post_review_comments
    ADD CONSTRAINT post_review_comments_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.post_review_requests
    ADD CONSTRAINT post_review_requests_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.post_review_requests
    ADD CONSTRAINT post_review_requests_token_key UNIQUE (token);

ALTER TABLE ONLY public.post_segments
    ADD CONSTRAINT post_segments_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.post_sets
    ADD CONSTRAINT post_sets_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.post_share_links
    ADD CONSTRAINT post_share_links_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.post_share_links
    ADD CONSTRAINT post_share_links_token_key UNIQUE (token);

ALTER TABLE ONLY public.post_styles
    ADD CONSTRAINT post_styles_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.publish_tasks
    ADD CONSTRAINT publish_tasks_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.scheduled_posts
    ADD CONSTRAINT scheduled_posts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.skills
    ADD CONSTRAINT skills_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.social_connections
    ADD CONSTRAINT social_connections_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.social_media_platforms
    ADD CONSTRAINT social_media_platforms_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.studio_deletions
    ADD CONSTRAINT studio_deletions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.sync_aliases
    ADD CONSTRAINT sync_aliases_pkey PRIMARY KEY (user_id, kind, local_id);

ALTER TABLE ONLY public.sync_changes
    ADD CONSTRAINT sync_changes_pkey PRIMARY KEY (user_id, kind, row_id);

ALTER TABLE ONLY public.sync_journals
    ADD CONSTRAINT sync_journals_pkey PRIMARY KEY (user_id);

ALTER TABLE ONLY public.telegram_connections
    ADD CONSTRAINT telegram_connections_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.telegram_connections
    ADD CONSTRAINT telegram_connections_user_id_key UNIQUE (user_id);

ALTER TABLE ONLY public.telegram_link_tokens
    ADD CONSTRAINT telegram_link_tokens_pkey PRIMARY KEY (token);

ALTER TABLE ONLY public.tool_connections
    ADD CONSTRAINT tool_connections_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tool_connector_calls
    ADD CONSTRAINT tool_connector_calls_call_id_key UNIQUE (call_id);

ALTER TABLE ONLY public.tool_connector_calls
    ADD CONSTRAINT tool_connector_calls_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tool_connector_events
    ADD CONSTRAINT tool_connector_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tool_connector_oauth_clients
    ADD CONSTRAINT tool_connector_oauth_clients_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.tool_connector_pending_calls
    ADD CONSTRAINT tool_connector_pending_calls_exec_call_id_key UNIQUE (exec_call_id);

ALTER TABLE ONLY public.tool_connector_pending_calls
    ADD CONSTRAINT tool_connector_pending_calls_origin_call_id_key UNIQUE (origin_call_id);

ALTER TABLE ONLY public.tool_connector_pending_calls
    ADD CONSTRAINT tool_connector_pending_calls_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.account_metric_days
    ADD CONSTRAINT uq_account_metric_days_connection_day UNIQUE (social_connection_id, day);

ALTER TABLE ONLY public.elements
    ADD CONSTRAINT uq_elements_user_slug UNIQUE (user_id, slug);

ALTER TABLE ONLY public.feed_entries
    ADD CONSTRAINT uq_feed_entries_source_guid UNIQUE (source_id, guid_hash);

ALTER TABLE ONLY public.feed_sources
    ADD CONSTRAINT uq_feed_sources_user_url UNIQUE (user_id, url);

ALTER TABLE ONLY public.image_generations
    ADD CONSTRAINT uq_image_generations_user_key UNIQUE (user_id, idempotency_key);

ALTER TABLE ONLY public.mastodon_apps
    ADD CONSTRAINT uq_mastodon_apps_instance_redirect UNIQUE (instance, redirect_uri);

ALTER TABLE ONLY public.media_folders
    ADD CONSTRAINT uq_media_folders_user_id UNIQUE (user_id, id);

ALTER TABLE ONLY public.platform_deletions
    ADD CONSTRAINT uq_platform_deletions_part UNIQUE (delivery_id, platform_post_id);

ALTER TABLE ONLY public.post_generation_posts
    ADD CONSTRAINT uq_post_generation_posts_save_key UNIQUE (save_key);

ALTER TABLE ONLY public.post_generations
    ADD CONSTRAINT uq_post_generations_task_id UNIQUE (task_id);

ALTER TABLE ONLY public.post_generations
    ADD CONSTRAINT uq_post_generations_user_key UNIQUE (user_id, client_key);

ALTER TABLE ONLY public.post_metric_days
    ADD CONSTRAINT uq_post_metric_days_post_day UNIQUE (social_connection_id, stream, platform_post_id, day);

ALTER TABLE ONLY public.post_segments
    ADD CONSTRAINT uq_post_segments_post_id_position UNIQUE (post_id, "position");

ALTER TABLE ONLY public.skills
    ADD CONSTRAINT uq_skills_user_slug UNIQUE (user_id, slug);

ALTER TABLE ONLY public.studio_deletions
    ADD CONSTRAINT uq_studio_deletions_object UNIQUE (kind, user_id, object_id);

ALTER TABLE ONLY public.sync_aliases
    ADD CONSTRAINT uq_sync_aliases_remote UNIQUE (user_id, kind, remote_id);

ALTER TABLE ONLY public.tool_connections
    ADD CONSTRAINT uq_tool_connections_user_server UNIQUE (user_id, server_url);

ALTER TABLE ONLY public.tool_connector_oauth_clients
    ADD CONSTRAINT uq_tool_connector_oauth_clients_issuer_redirect UNIQUE (issuer, redirect_uri);

ALTER TABLE ONLY public.video_generations
    ADD CONSTRAINT uq_video_generations_user_key UNIQUE (user_id, idempotency_key);

ALTER TABLE ONLY public.webhook_deliveries
    ADD CONSTRAINT uq_webhook_deliveries_event_endpoint UNIQUE (event_id, endpoint_id);

ALTER TABLE ONLY public.x_imported_posts
    ADD CONSTRAINT uq_x_imported_posts_connection_post UNIQUE (social_connection_id, platform_post_id);

ALTER TABLE ONLY public.x_imported_replies
    ADD CONSTRAINT uq_x_imported_replies_connection_post UNIQUE (social_connection_id, platform_post_id);

ALTER TABLE ONLY public.x_received_replies
    ADD CONSTRAINT uq_x_received_replies_connection_post UNIQUE (social_connection_id, platform_post_id);

ALTER TABLE ONLY public.x_reply_anchors
    ADD CONSTRAINT uq_x_reply_anchors_connection_tweet UNIQUE (social_connection_id, tweet_id);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.video_generations
    ADD CONSTRAINT video_generations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.webhook_deliveries
    ADD CONSTRAINT webhook_deliveries_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.webhook_endpoints
    ADD CONSTRAINT webhook_endpoints_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.webhook_events
    ADD CONSTRAINT webhook_events_dedupe_key_key UNIQUE (dedupe_key);

ALTER TABLE ONLY public.webhook_events
    ADD CONSTRAINT webhook_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.x_import_runs
    ADD CONSTRAINT x_import_runs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.x_imported_posts
    ADD CONSTRAINT x_imported_posts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.x_imported_replies
    ADD CONSTRAINT x_imported_replies_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.x_received_replies
    ADD CONSTRAINT x_received_replies_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.x_reply_anchors
    ADD CONSTRAINT x_reply_anchors_pkey PRIMARY KEY (id);

CREATE INDEX ix_agent_requests_user_id ON public.agent_requests USING btree (user_id);

CREATE INDEX ix_agent_requests_user_id_status ON public.agent_requests USING btree (user_id, status);

CREATE INDEX ix_agent_requests_user_status_created ON public.agent_requests USING btree (user_id, status, created_at);

CREATE UNIQUE INDEX ix_ai_models_slug ON public.ai_models USING btree (slug);

CREATE INDEX ix_api_keys_user_id ON public.api_keys USING btree (user_id);

CREATE INDEX ix_assistant_edit_logs_ref ON public.assistant_edit_logs USING btree (ref_kind, ref_id, user_id);

CREATE INDEX ix_assistant_edit_logs_state_created ON public.assistant_edit_logs USING btree (content_state, created_at);

CREATE INDEX ix_assistant_edit_logs_user_created ON public.assistant_edit_logs USING btree (user_id, created_at);

CREATE INDEX ix_assistant_requests_generation_id ON public.assistant_requests USING btree (generation_id) WHERE (generation_id IS NOT NULL);

CREATE INDEX ix_assistant_requests_user_id ON public.assistant_requests USING btree (user_id);

CREATE INDEX ix_assistant_requests_user_status_created ON public.assistant_requests USING btree (user_id, status, created_at);

CREATE INDEX ix_chat_attachments_session ON public.chat_attachments USING btree (session_id);

CREATE INDEX ix_chat_attachments_status_created ON public.chat_attachments USING btree (status, created_at);

CREATE INDEX ix_chat_attachments_user_created ON public.chat_attachments USING btree (user_id, created_at);

CREATE INDEX ix_connection_publish_prefs_user_id ON public.connection_publish_prefs USING btree (user_id);

CREATE INDEX ix_elements_user_id ON public.elements USING btree (user_id);

CREATE INDEX ix_email_log_user_sent_at ON public.email_log USING btree (user_id, sent_at);

CREATE INDEX ix_email_log_user_type ON public.email_log USING btree (user_id, email_type);

CREATE UNIQUE INDEX ix_email_notification_preferences_user_id ON public.email_notification_preferences USING btree (user_id);

CREATE INDEX ix_email_preference_changes_preference_created ON public.email_preference_changes USING btree (preference, created_at);

CREATE INDEX ix_email_preference_changes_user_created ON public.email_preference_changes USING btree (user_id, created_at);

CREATE UNIQUE INDEX ix_email_suppression_email ON public.email_suppression USING btree (email);

CREATE INDEX ix_feed_entries_source_status ON public.feed_entries USING btree (source_id, status);

CREATE INDEX ix_feed_sources_due ON public.feed_sources USING btree (next_poll_at);

CREATE INDEX ix_feed_sources_mcp_grant_id ON public.feed_sources USING btree (mcp_grant_id) WHERE (mcp_grant_id IS NOT NULL);

CREATE INDEX ix_feed_sources_user_id ON public.feed_sources USING btree (user_id);

CREATE INDEX ix_image_generations_generation_id ON public.image_generations USING btree (generation_id) WHERE (generation_id IS NOT NULL);

CREATE INDEX ix_image_generations_open ON public.image_generations USING btree (user_id) WHERE ((status)::text = ANY ((ARRAY['queued'::character varying, 'running'::character varying])::text[]));

CREATE INDEX ix_image_generations_user_created ON public.image_generations USING btree (user_id, created_at);

CREATE UNIQUE INDEX ix_languages_slug ON public.languages USING btree (slug);

CREATE INDEX ix_mcp_audit_events_created ON public.mcp_audit_events USING btree (created_at);

CREATE INDEX ix_mcp_audit_events_user_created ON public.mcp_audit_events USING btree (user_id, created_at);

CREATE INDEX ix_mcp_call_logs_created ON public.mcp_call_logs USING btree (created_at);

CREATE INDEX ix_mcp_call_logs_user_created ON public.mcp_call_logs USING btree (user_id, created_at);

CREATE INDEX ix_mcp_oauth_clients_created_at ON public.mcp_oauth_clients USING btree (created_at);

CREATE INDEX ix_mcp_oauth_grants_user_id ON public.mcp_oauth_grants USING btree (user_id);

CREATE INDEX ix_mcp_oauth_grants_user_revoked ON public.mcp_oauth_grants USING btree (user_id, revoked_at);

CREATE INDEX ix_mcp_oauth_refresh_tokens_grant_id ON public.mcp_oauth_refresh_tokens USING btree (grant_id);

CREATE INDEX ix_mcp_oauth_refresh_tokens_user_id ON public.mcp_oauth_refresh_tokens USING btree (user_id);

CREATE INDEX ix_media_assets_user_created ON public.media_assets USING btree (user_id, created_at);

CREATE INDEX ix_media_assets_user_etag ON public.media_assets USING btree (user_id, content_etag);

CREATE INDEX ix_media_assets_user_folder_created ON public.media_assets USING btree (user_id, folder_id, created_at);

CREATE INDEX ix_media_assets_user_original_etag ON public.media_assets USING btree (user_id, original_etag);

CREATE INDEX ix_media_object_retirements_legacy_asset_id ON public.media_object_retirements USING btree (legacy_asset_id);

CREATE INDEX ix_media_video_notes_user_id ON public.media_video_notes USING btree (user_id);

CREATE UNIQUE INDEX ix_modes_slug ON public.modes USING btree (slug);

CREATE INDEX ix_notifications_user_created ON public.notifications USING btree (user_id, created_at);

CREATE INDEX ix_notifications_user_id ON public.notifications USING btree (user_id);

CREATE INDEX ix_notifications_user_unread ON public.notifications USING btree (user_id, read_at);

CREATE INDEX ix_platform_deletions_post_id ON public.platform_deletions USING btree (post_id);

CREATE INDEX ix_platform_deletions_user_id ON public.platform_deletions USING btree (user_id);

CREATE INDEX ix_post_generation_posts_generation_id ON public.post_generation_posts USING btree (generation_id);

CREATE INDEX ix_post_generation_posts_post_id ON public.post_generation_posts USING btree (post_id);

CREATE INDEX ix_post_generations_created_at ON public.post_generations USING btree (created_at);

CREATE INDEX ix_post_generations_grant_id ON public.post_generations USING btree (grant_id);

CREATE INDEX ix_post_generations_media_open ON public.post_generations USING btree (claimed_at) WHERE ((media IS NOT NULL) AND ((status)::text = ANY ((ARRAY['claimed'::character varying, 'queued'::character varying])::text[])));

CREATE INDEX ix_post_generations_parent_id ON public.post_generations USING btree (parent_id);

CREATE INDEX ix_post_generations_session_id ON public.post_generations USING btree (session_id);

CREATE INDEX ix_post_generations_user_created ON public.post_generations USING btree (user_id, created_at);

CREATE INDEX ix_post_label_links_label_id ON public.post_label_links USING btree (label_id);

CREATE INDEX ix_post_media_asset_id ON public.post_media USING btree (asset_id);

CREATE INDEX ix_post_media_expires_at_status ON public.post_media USING btree (expires_at, status);

CREATE INDEX ix_post_media_post_id ON public.post_media USING btree (post_id);

CREATE INDEX ix_post_media_segment_id ON public.post_media USING btree (segment_id);

CREATE INDEX ix_post_media_unplaced_created_at ON public.post_media USING btree (created_at) WHERE unplaced;

CREATE INDEX ix_post_media_user_id ON public.post_media USING btree (user_id);

CREATE INDEX ix_post_metric_days_connection_day ON public.post_metric_days USING btree (social_connection_id, day);

CREATE INDEX ix_post_plug_runs_next_check ON public.post_plug_runs USING btree (next_check_at) WHERE (next_check_at IS NOT NULL);

CREATE INDEX ix_post_plug_runs_post_id ON public.post_plug_runs USING btree (post_id);

CREATE INDEX ix_post_plug_runs_reply_sent ON public.post_plug_runs USING btree (social_connection_id, reply_sent_at) WHERE (reply_sent_at IS NOT NULL);

CREATE INDEX ix_post_review_comments_request_created ON public.post_review_comments USING btree (request_id, created_at);

CREATE INDEX ix_post_review_requests_created_by ON public.post_review_requests USING btree (created_by);

CREATE INDEX ix_post_review_requests_post_id ON public.post_review_requests USING btree (post_id);

CREATE INDEX ix_post_segments_post_id ON public.post_segments USING btree (post_id);

CREATE INDEX ix_post_share_links_created_by ON public.post_share_links USING btree (created_by);

CREATE UNIQUE INDEX ix_post_styles_slug ON public.post_styles USING btree (slug);

CREATE INDEX ix_posts_media_fee_charged ON public.posts USING btree (user_id, media_fee_charged_at) WHERE (media_fee_charged_at IS NOT NULL);

CREATE INDEX ix_posts_plug_mcp_grant_id ON public.posts USING btree (plug_mcp_grant_id) WHERE (plug_mcp_grant_id IS NOT NULL);

CREATE INDEX ix_posts_repeat_mcp_grant_id ON public.posts USING btree (repeat_mcp_grant_id) WHERE (repeat_mcp_grant_id IS NOT NULL);

CREATE INDEX ix_posts_repeat_series ON public.posts USING btree (id) WHERE (repeat_interval IS NOT NULL);

CREATE INDEX ix_posts_source_post_id ON public.posts USING btree (source_post_id);

CREATE INDEX ix_posts_user_id ON public.posts USING btree (user_id);

CREATE INDEX ix_posts_user_id_event_date ON public.posts USING btree (user_id, event_date);

CREATE INDEX ix_posts_user_id_status ON public.posts USING btree (user_id, status);

CREATE INDEX ix_publish_tasks_batch_id ON public.publish_tasks USING btree (batch_id);

CREATE INDEX ix_publish_tasks_next_part_at ON public.publish_tasks USING btree (next_part_at) WHERE (next_part_at IS NOT NULL);

CREATE INDEX ix_publish_tasks_post_id ON public.publish_tasks USING btree (post_id);

CREATE INDEX ix_publish_tasks_status ON public.publish_tasks USING btree (status);

CREATE INDEX ix_publish_tasks_user_created ON public.publish_tasks USING btree (user_id, created_at);

CREATE INDEX ix_scheduled_posts_next_part_at ON public.scheduled_posts USING btree (next_part_at) WHERE (next_part_at IS NOT NULL);

CREATE INDEX ix_scheduled_posts_post_id ON public.scheduled_posts USING btree (post_id);

CREATE INDEX ix_scheduled_posts_status_scheduled_at ON public.scheduled_posts USING btree (status, scheduled_at);

CREATE INDEX ix_scheduled_posts_user_id ON public.scheduled_posts USING btree (user_id);

CREATE INDEX ix_skills_cover_asset_id ON public.skills USING btree (cover_asset_id);

CREATE INDEX ix_skills_user_id ON public.skills USING btree (user_id);

CREATE INDEX ix_social_connections_audit_auto_due ON public.social_connections USING btree (audit_auto_next_run_at) WHERE (audit_auto_enabled IS TRUE);

CREATE INDEX ix_social_connections_user_id ON public.social_connections USING btree (user_id);

CREATE UNIQUE INDEX ix_social_media_platforms_slug ON public.social_media_platforms USING btree (slug);

CREATE INDEX ix_studio_deletions_deleted_at ON public.studio_deletions USING btree (deleted_at);

CREATE INDEX ix_studio_deletions_user_id ON public.studio_deletions USING btree (user_id);

CREATE INDEX ix_sync_changes_feed ON public.sync_changes USING btree (user_id, xid, seq);

CREATE INDEX ix_telegram_connections_chat_id ON public.telegram_connections USING btree (chat_id);

CREATE INDEX ix_telegram_connections_user_id ON public.telegram_connections USING btree (user_id);

CREATE INDEX ix_telegram_link_tokens_user_id ON public.telegram_link_tokens USING btree (user_id);

CREATE INDEX ix_tool_connections_user_id ON public.tool_connections USING btree (user_id);

CREATE INDEX ix_tool_connector_calls_connection_id ON public.tool_connector_calls USING btree (connection_id);

CREATE INDEX ix_tool_connector_calls_created ON public.tool_connector_calls USING btree (created_at);

CREATE INDEX ix_tool_connector_calls_user_created ON public.tool_connector_calls USING btree (user_id, created_at);

CREATE INDEX ix_tool_connector_events_connection_id ON public.tool_connector_events USING btree (connection_id);

CREATE INDEX ix_tool_connector_events_created ON public.tool_connector_events USING btree (created_at);

CREATE INDEX ix_tool_connector_events_user_created ON public.tool_connector_events USING btree (user_id, created_at);

CREATE INDEX ix_tool_connector_pending_calls_connection_id ON public.tool_connector_pending_calls USING btree (connection_id);

CREATE INDEX ix_tool_connector_pending_calls_user_created ON public.tool_connector_pending_calls USING btree (user_id, created_at);

CREATE UNIQUE INDEX ix_users_email ON public.users USING btree (email);

CREATE UNIQUE INDEX ix_users_email_lower_unique ON public.users USING btree (lower((email)::text));

CREATE UNIQUE INDEX ix_users_google_id ON public.users USING btree (google_id);

CREATE INDEX ix_users_grace_deadline ON public.users USING btree (grace_deadline) WHERE (grace_deadline IS NOT NULL);

CREATE INDEX ix_users_past_due_since ON public.users USING btree (past_due_since) WHERE (past_due_since IS NOT NULL);

CREATE UNIQUE INDEX ix_users_stripe_customer_id ON public.users USING btree (stripe_customer_id) WHERE (stripe_customer_id IS NOT NULL);

CREATE INDEX ix_users_stripe_subscription_id ON public.users USING btree (stripe_subscription_id);

CREATE UNIQUE INDEX ix_users_x_user_id ON public.users USING btree (x_user_id) WHERE (x_user_id IS NOT NULL);

CREATE INDEX ix_video_generations_offer ON public.video_generations USING btree (user_id, offer_id) WHERE (offer_id IS NOT NULL);

CREATE INDEX ix_video_generations_open ON public.video_generations USING btree (user_id) WHERE ((status)::text = ANY ((ARRAY['queued'::character varying, 'running'::character varying, 'finalizing'::character varying])::text[]));

CREATE INDEX ix_video_generations_user_created ON public.video_generations USING btree (user_id, created_at);

CREATE INDEX ix_webhook_deliveries_due ON public.webhook_deliveries USING btree (next_attempt_at) WHERE ((status)::text = 'pending'::text);

CREATE INDEX ix_webhook_deliveries_endpoint_created ON public.webhook_deliveries USING btree (endpoint_id, created_at);

CREATE INDEX ix_webhook_endpoints_mcp_grant_id ON public.webhook_endpoints USING btree (mcp_grant_id);

CREATE INDEX ix_webhook_endpoints_user_id ON public.webhook_endpoints USING btree (user_id);

CREATE INDEX ix_webhook_events_created_at ON public.webhook_events USING btree (created_at);

CREATE INDEX ix_webhook_events_user_id ON public.webhook_events USING btree (user_id);

CREATE INDEX ix_x_import_runs_active_heartbeat ON public.x_import_runs USING btree (heartbeat_at) WHERE ((status)::text = ANY ((ARRAY['pending'::character varying, 'running'::character varying])::text[]));

CREATE INDEX ix_x_import_runs_connection_created ON public.x_import_runs USING btree (social_connection_id, created_at);

CREATE INDEX ix_x_import_runs_social_connection_id ON public.x_import_runs USING btree (social_connection_id);

CREATE INDEX ix_x_import_runs_status ON public.x_import_runs USING btree (status);

CREATE INDEX ix_x_import_runs_user_status_created ON public.x_import_runs USING btree (user_id, status, created_at);

CREATE INDEX ix_x_imported_posts_connection_posted ON public.x_imported_posts USING btree (social_connection_id, posted_at);

CREATE INDEX ix_x_imported_replies_connection_parent ON public.x_imported_replies USING btree (social_connection_id, parent_post_id);

CREATE INDEX ix_x_imported_replies_connection_posted ON public.x_imported_replies USING btree (social_connection_id, posted_at);

CREATE INDEX ix_x_received_replies_connection_conversation ON public.x_received_replies USING btree (social_connection_id, conversation_id);

CREATE INDEX ix_x_received_replies_connection_parent ON public.x_received_replies USING btree (social_connection_id, parent_post_id);

CREATE INDEX ix_x_received_replies_connection_posted ON public.x_received_replies USING btree (social_connection_id, posted_at);

CREATE INDEX ix_x_received_replies_unanswered ON public.x_received_replies USING btree (social_connection_id, posted_at) WHERE (answered_reply_id IS NULL);

CREATE UNIQUE INDEX uq_agent_requests_task_id ON public.agent_requests USING btree (task_id);

CREATE UNIQUE INDEX uq_chat_share_links_live_chat ON public.chat_share_links USING btree (user_id, session_id) WHERE (revoked_at IS NULL);

CREATE UNIQUE INDEX uq_email_log_delivery_episode ON public.email_log USING btree (user_id, email_type, dedup_key) WHERE (dedup_key IS NOT NULL);

CREATE UNIQUE INDEX uq_mcp_grants_live ON public.mcp_oauth_grants USING btree (user_id, client_id) WHERE (revoked_at IS NULL);

CREATE UNIQUE INDEX uq_media_folders_sibling_name ON public.media_folders USING btree (user_id, parent_id, lower((name)::text)) NULLS NOT DISTINCT;

CREATE UNIQUE INDEX uq_notifications_dedup ON public.notifications USING btree (user_id, type, dedup_key) WHERE (dedup_key IS NOT NULL);

CREATE UNIQUE INDEX uq_post_labels_user_lower_name ON public.post_labels USING btree (user_id, lower((name)::text));

CREATE UNIQUE INDEX uq_post_plug_runs_publish_task ON public.post_plug_runs USING btree (publish_task_id) WHERE (publish_task_id IS NOT NULL);

CREATE UNIQUE INDEX uq_post_plug_runs_scheduled_post ON public.post_plug_runs USING btree (scheduled_post_id) WHERE (scheduled_post_id IS NOT NULL);

CREATE UNIQUE INDEX uq_post_review_requests_live_post ON public.post_review_requests USING btree (post_id) WHERE (revoked_at IS NULL);

CREATE UNIQUE INDEX uq_post_sets_user_lower_name ON public.post_sets USING btree (user_id, lower((name)::text));

CREATE UNIQUE INDEX uq_post_share_links_live_post ON public.post_share_links USING btree (post_id) WHERE (revoked_at IS NULL);

CREATE UNIQUE INDEX uq_posts_idempotency ON public.posts USING btree (user_id, idempotency_key) WHERE (idempotency_key IS NOT NULL);

CREATE UNIQUE INDEX uq_posts_repeat_occurrence ON public.posts USING btree (repeat_source_id, repeat_occurrence_at) WHERE (repeat_source_id IS NOT NULL);

CREATE UNIQUE INDEX uq_publish_tasks_active ON public.publish_tasks USING btree (post_id, social_connection_id) WHERE (((status)::text = ANY ((ARRAY['pending'::character varying, 'publishing'::character varying])::text[])) AND (post_id IS NOT NULL));

CREATE UNIQUE INDEX uq_publish_tasks_idempotency ON public.publish_tasks USING btree (user_id, idempotency_key) WHERE (idempotency_key IS NOT NULL);

CREATE UNIQUE INDEX uq_scheduled_posts_idempotency ON public.scheduled_posts USING btree (user_id, idempotency_key) WHERE (idempotency_key IS NOT NULL);

CREATE UNIQUE INDEX uq_social_connections_platform_account ON public.social_connections USING btree (platform, platform_user_id) WHERE ((platform_user_id IS NOT NULL) AND (ownership_exempt IS FALSE));

CREATE UNIQUE INDEX uq_tool_connections_user_chat_slug ON public.tool_connections USING btree (user_id, chat_slug) WHERE (chat_slug IS NOT NULL);

CREATE UNIQUE INDEX uq_x_import_runs_active ON public.x_import_runs USING btree (social_connection_id) WHERE ((status)::text = ANY ((ARRAY['pending'::character varying, 'running'::character varying])::text[]));

CREATE UNIQUE INDEX uq_x_import_runs_idempotency ON public.x_import_runs USING btree (user_id, idempotency_key) WHERE (idempotency_key IS NOT NULL);

CREATE TRIGGER sync_note AFTER INSERT OR DELETE OR UPDATE OF file_name, alt_text, folder_id, deleted_at, status, keep_in_library ON public.media_assets FOR EACH ROW EXECUTE FUNCTION public.sync_note('media', 'id');

CREATE TRIGGER sync_note AFTER INSERT OR DELETE OR UPDATE OF name, parent_id ON public.media_folders FOR EACH ROW EXECUTE FUNCTION public.sync_note('folder', 'id');

CREATE TRIGGER sync_note AFTER INSERT OR DELETE ON public.post_label_links FOR EACH ROW EXECUTE FUNCTION public.sync_note('post', 'post_id');

CREATE TRIGGER sync_note AFTER INSERT OR DELETE OR UPDATE OF name, color ON public.post_labels FOR EACH ROW EXECUTE FUNCTION public.sync_note('label', 'id');

CREATE TRIGGER sync_note AFTER INSERT OR DELETE OR UPDATE OF segment_id, "position", alt_text, status, asset_id, unplaced ON public.post_media FOR EACH ROW EXECUTE FUNCTION public.sync_note('post', 'post_id');

CREATE TRIGGER sync_note AFTER INSERT OR DELETE OR UPDATE OF content, "position", delay_seconds ON public.post_segments FOR EACH ROW EXECUTE FUNCTION public.sync_note('post', 'post_id');

CREATE TRIGGER sync_note AFTER INSERT OR DELETE OR UPDATE OF content, status, social_connection_id, topic_tag, community_id, share_with_followers, per_connection_settings, is_ghost, event_date, first_comment, first_comment_delay_seconds, plug_min_likes, plug_window_minutes, plug_reply, plug_repost, repeat_interval, repeat_until ON public.posts FOR EACH ROW EXECUTE FUNCTION public.sync_note('post', 'id');

CREATE TRIGGER sync_note AFTER INSERT OR DELETE OR UPDATE OF status, last_error, failure_code, platform_post_url, published_part_count ON public.publish_tasks FOR EACH ROW EXECUTE FUNCTION public.sync_note('post', 'post_id');

CREATE TRIGGER sync_note AFTER INSERT OR DELETE OR UPDATE OF status, scheduled_at, last_error, failure_code, platform_post_url, published_part_count, mode ON public.scheduled_posts FOR EACH ROW EXECUTE FUNCTION public.sync_note('post', 'post_id');

CREATE TRIGGER sync_note AFTER INSERT OR DELETE OR UPDATE OF name, slug, description, instructions, kind, auto_apply, always, enabled, customized, cover_asset_id ON public.skills FOR EACH ROW EXECUTE FUNCTION public.sync_note('skill', 'id');

ALTER TABLE ONLY public.account_metric_days
    ADD CONSTRAINT account_metric_days_social_connection_id_fkey FOREIGN KEY (social_connection_id) REFERENCES public.social_connections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.account_metric_days
    ADD CONSTRAINT account_metric_days_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT api_keys_grant_id_fkey FOREIGN KEY (grant_id) REFERENCES public.mcp_oauth_grants(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.api_keys
    ADD CONSTRAINT api_keys_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.assistant_edit_logs
    ADD CONSTRAINT assistant_edit_logs_request_id_fkey FOREIGN KEY (request_id) REFERENCES public.assistant_requests(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.assistant_edit_logs
    ADD CONSTRAINT assistant_edit_logs_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.assistant_requests
    ADD CONSTRAINT assistant_requests_generation_id_fkey FOREIGN KEY (generation_id) REFERENCES public.post_generations(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.chat_attachments
    ADD CONSTRAINT chat_attachments_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.chat_share_links
    ADD CONSTRAINT chat_share_links_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.cloud_links
    ADD CONSTRAINT cloud_links_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.connection_publish_prefs
    ADD CONSTRAINT connection_publish_prefs_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES public.social_connections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.connection_publish_prefs
    ADD CONSTRAINT connection_publish_prefs_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.posts
    ADD CONSTRAINT drafts_social_connection_id_fkey FOREIGN KEY (social_connection_id) REFERENCES public.social_connections(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.posts
    ADD CONSTRAINT drafts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.elements
    ADD CONSTRAINT elements_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.email_log
    ADD CONSTRAINT email_log_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.email_notification_preferences
    ADD CONSTRAINT email_notification_preferences_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.email_preference_changes
    ADD CONSTRAINT email_preference_changes_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.feed_entries
    ADD CONSTRAINT feed_entries_post_id_fkey FOREIGN KEY (post_id) REFERENCES public.posts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.feed_entries
    ADD CONSTRAINT feed_entries_source_id_fkey FOREIGN KEY (source_id) REFERENCES public.feed_sources(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.feed_sources
    ADD CONSTRAINT feed_sources_mcp_grant_id_fkey FOREIGN KEY (mcp_grant_id) REFERENCES public.mcp_oauth_grants(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.feed_sources
    ADD CONSTRAINT feed_sources_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.elements
    ADD CONSTRAINT fk_elements_voice_id FOREIGN KEY (voice_id) REFERENCES public.elements(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.media_assets
    ADD CONSTRAINT fk_media_assets_folder FOREIGN KEY (user_id, folder_id) REFERENCES public.media_folders(user_id, id) ON DELETE SET NULL (folder_id);

ALTER TABLE ONLY public.media_folders
    ADD CONSTRAINT fk_media_folders_parent FOREIGN KEY (user_id, parent_id) REFERENCES public.media_folders(user_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.posts
    ADD CONSTRAINT fk_posts_mcp_grant FOREIGN KEY (mcp_grant_id) REFERENCES public.mcp_oauth_grants(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.posts
    ADD CONSTRAINT fk_posts_source_post_id_posts FOREIGN KEY (source_post_id) REFERENCES public.posts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.publish_tasks
    ADD CONSTRAINT fk_publish_tasks_mcp_grant FOREIGN KEY (mcp_grant_id) REFERENCES public.mcp_oauth_grants(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.scheduled_posts
    ADD CONSTRAINT fk_scheduled_posts_mcp_grant FOREIGN KEY (mcp_grant_id) REFERENCES public.mcp_oauth_grants(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_mcp_default_connection_id FOREIGN KEY (mcp_default_connection_id) REFERENCES public.social_connections(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_media_default_folder FOREIGN KEY (media_default_folder_id) REFERENCES public.media_folders(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.x_import_runs
    ADD CONSTRAINT fk_x_import_runs_initiated_by_user FOREIGN KEY (initiated_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.image_generations
    ADD CONSTRAINT image_generations_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES public.media_assets(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.image_generations
    ADD CONSTRAINT image_generations_chat_attachment_id_fkey FOREIGN KEY (chat_attachment_id) REFERENCES public.chat_attachments(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.image_generations
    ADD CONSTRAINT image_generations_generation_id_fkey FOREIGN KEY (generation_id) REFERENCES public.post_generations(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.image_generations
    ADD CONSTRAINT image_generations_media_id_fkey FOREIGN KEY (media_id) REFERENCES public.post_media(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.image_generations
    ADD CONSTRAINT image_generations_post_id_fkey FOREIGN KEY (post_id) REFERENCES public.posts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.image_generations
    ADD CONSTRAINT image_generations_segment_id_fkey FOREIGN KEY (segment_id) REFERENCES public.post_segments(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.image_generations
    ADD CONSTRAINT image_generations_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.install_owner
    ADD CONSTRAINT install_owner_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.mcp_audit_events
    ADD CONSTRAINT mcp_audit_events_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.mcp_call_logs
    ADD CONSTRAINT mcp_call_logs_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.mcp_oauth_grants
    ADD CONSTRAINT mcp_oauth_grants_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.mcp_oauth_refresh_tokens
    ADD CONSTRAINT mcp_oauth_refresh_tokens_grant_id_fkey FOREIGN KEY (grant_id) REFERENCES public.mcp_oauth_grants(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.mcp_oauth_refresh_tokens
    ADD CONSTRAINT mcp_oauth_refresh_tokens_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.media_assets
    ADD CONSTRAINT media_assets_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.media_folders
    ADD CONSTRAINT media_folders_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.media_video_notes
    ADD CONSTRAINT media_video_notes_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES public.media_assets(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.media_video_notes
    ADD CONSTRAINT media_video_notes_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.platform_deletions
    ADD CONSTRAINT platform_deletions_social_connection_id_fkey FOREIGN KEY (social_connection_id) REFERENCES public.social_connections(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.platform_deletions
    ADD CONSTRAINT platform_deletions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_generation_posts
    ADD CONSTRAINT post_generation_posts_generation_id_fkey FOREIGN KEY (generation_id) REFERENCES public.post_generations(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_generation_posts
    ADD CONSTRAINT post_generation_posts_post_id_fkey FOREIGN KEY (post_id) REFERENCES public.posts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.post_generations
    ADD CONSTRAINT post_generations_grant_id_fkey FOREIGN KEY (grant_id) REFERENCES public.mcp_oauth_grants(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.post_generations
    ADD CONSTRAINT post_generations_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES public.post_generations(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.post_generations
    ADD CONSTRAINT post_generations_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_label_links
    ADD CONSTRAINT post_label_links_label_id_fkey FOREIGN KEY (label_id) REFERENCES public.post_labels(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_label_links
    ADD CONSTRAINT post_label_links_post_id_fkey FOREIGN KEY (post_id) REFERENCES public.posts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_labels
    ADD CONSTRAINT post_labels_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_media
    ADD CONSTRAINT post_media_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES public.media_assets(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.post_media
    ADD CONSTRAINT post_media_post_id_fkey FOREIGN KEY (post_id) REFERENCES public.posts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_media
    ADD CONSTRAINT post_media_segment_id_fkey FOREIGN KEY (segment_id) REFERENCES public.post_segments(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_media
    ADD CONSTRAINT post_media_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.post_metric_days
    ADD CONSTRAINT post_metric_days_social_connection_id_fkey FOREIGN KEY (social_connection_id) REFERENCES public.social_connections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_metric_days
    ADD CONSTRAINT post_metric_days_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_plug_runs
    ADD CONSTRAINT post_plug_runs_post_id_fkey FOREIGN KEY (post_id) REFERENCES public.posts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_plug_runs
    ADD CONSTRAINT post_plug_runs_publish_task_id_fkey FOREIGN KEY (publish_task_id) REFERENCES public.publish_tasks(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_plug_runs
    ADD CONSTRAINT post_plug_runs_scheduled_post_id_fkey FOREIGN KEY (scheduled_post_id) REFERENCES public.scheduled_posts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_plug_runs
    ADD CONSTRAINT post_plug_runs_social_connection_id_fkey FOREIGN KEY (social_connection_id) REFERENCES public.social_connections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_plug_runs
    ADD CONSTRAINT post_plug_runs_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_review_comments
    ADD CONSTRAINT post_review_comments_request_id_fkey FOREIGN KEY (request_id) REFERENCES public.post_review_requests(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_review_requests
    ADD CONSTRAINT post_review_requests_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_review_requests
    ADD CONSTRAINT post_review_requests_post_id_fkey FOREIGN KEY (post_id) REFERENCES public.posts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_segments
    ADD CONSTRAINT post_segments_post_id_fkey FOREIGN KEY (post_id) REFERENCES public.posts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_segments
    ADD CONSTRAINT post_segments_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.post_sets
    ADD CONSTRAINT post_sets_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_share_links
    ADD CONSTRAINT post_share_links_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.post_share_links
    ADD CONSTRAINT post_share_links_post_id_fkey FOREIGN KEY (post_id) REFERENCES public.posts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.posts
    ADD CONSTRAINT posts_plug_mcp_grant_id_fkey FOREIGN KEY (plug_mcp_grant_id) REFERENCES public.mcp_oauth_grants(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.posts
    ADD CONSTRAINT posts_repeat_mcp_grant_id_fkey FOREIGN KEY (repeat_mcp_grant_id) REFERENCES public.mcp_oauth_grants(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.posts
    ADD CONSTRAINT posts_repeat_source_id_fkey FOREIGN KEY (repeat_source_id) REFERENCES public.posts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.publish_tasks
    ADD CONSTRAINT publish_tasks_social_connection_id_fkey FOREIGN KEY (social_connection_id) REFERENCES public.social_connections(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.publish_tasks
    ADD CONSTRAINT publish_tasks_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.scheduled_posts
    ADD CONSTRAINT scheduled_posts_post_id_fkey FOREIGN KEY (post_id) REFERENCES public.posts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.scheduled_posts
    ADD CONSTRAINT scheduled_posts_social_connection_id_fkey FOREIGN KEY (social_connection_id) REFERENCES public.social_connections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.scheduled_posts
    ADD CONSTRAINT scheduled_posts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.skills
    ADD CONSTRAINT skills_cover_asset_id_fkey FOREIGN KEY (cover_asset_id) REFERENCES public.media_assets(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.skills
    ADD CONSTRAINT skills_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.social_connections
    ADD CONSTRAINT social_connections_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.sync_aliases
    ADD CONSTRAINT sync_aliases_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.cloud_links(user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sync_changes
    ADD CONSTRAINT sync_changes_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.sync_journals(user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.sync_journals
    ADD CONSTRAINT sync_journals_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.telegram_connections
    ADD CONSTRAINT telegram_connections_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.telegram_link_tokens
    ADD CONSTRAINT telegram_link_tokens_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tool_connections
    ADD CONSTRAINT tool_connections_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tool_connector_calls
    ADD CONSTRAINT tool_connector_calls_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES public.tool_connections(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.tool_connector_calls
    ADD CONSTRAINT tool_connector_calls_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tool_connector_events
    ADD CONSTRAINT tool_connector_events_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES public.tool_connections(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.tool_connector_events
    ADD CONSTRAINT tool_connector_events_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tool_connector_pending_calls
    ADD CONSTRAINT tool_connector_pending_calls_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES public.tool_connections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tool_connector_pending_calls
    ADD CONSTRAINT tool_connector_pending_calls_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.video_generations
    ADD CONSTRAINT video_generations_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES public.media_assets(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.video_generations
    ADD CONSTRAINT video_generations_chat_attachment_id_fkey FOREIGN KEY (chat_attachment_id) REFERENCES public.chat_attachments(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.video_generations
    ADD CONSTRAINT video_generations_media_id_fkey FOREIGN KEY (media_id) REFERENCES public.post_media(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.video_generations
    ADD CONSTRAINT video_generations_post_id_fkey FOREIGN KEY (post_id) REFERENCES public.posts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.video_generations
    ADD CONSTRAINT video_generations_segment_id_fkey FOREIGN KEY (segment_id) REFERENCES public.post_segments(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.video_generations
    ADD CONSTRAINT video_generations_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.webhook_deliveries
    ADD CONSTRAINT webhook_deliveries_endpoint_id_fkey FOREIGN KEY (endpoint_id) REFERENCES public.webhook_endpoints(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.webhook_deliveries
    ADD CONSTRAINT webhook_deliveries_event_id_fkey FOREIGN KEY (event_id) REFERENCES public.webhook_events(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.webhook_endpoints
    ADD CONSTRAINT webhook_endpoints_mcp_grant_id_fkey FOREIGN KEY (mcp_grant_id) REFERENCES public.mcp_oauth_grants(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.webhook_endpoints
    ADD CONSTRAINT webhook_endpoints_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.webhook_events
    ADD CONSTRAINT webhook_events_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.x_import_runs
    ADD CONSTRAINT x_import_runs_social_connection_id_fkey FOREIGN KEY (social_connection_id) REFERENCES public.social_connections(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.x_import_runs
    ADD CONSTRAINT x_import_runs_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.x_imported_posts
    ADD CONSTRAINT x_imported_posts_import_run_id_fkey FOREIGN KEY (import_run_id) REFERENCES public.x_import_runs(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.x_imported_posts
    ADD CONSTRAINT x_imported_posts_social_connection_id_fkey FOREIGN KEY (social_connection_id) REFERENCES public.social_connections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.x_imported_posts
    ADD CONSTRAINT x_imported_posts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.x_imported_replies
    ADD CONSTRAINT x_imported_replies_import_run_id_fkey FOREIGN KEY (import_run_id) REFERENCES public.x_import_runs(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.x_imported_replies
    ADD CONSTRAINT x_imported_replies_social_connection_id_fkey FOREIGN KEY (social_connection_id) REFERENCES public.social_connections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.x_imported_replies
    ADD CONSTRAINT x_imported_replies_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.x_received_replies
    ADD CONSTRAINT x_received_replies_import_run_id_fkey FOREIGN KEY (import_run_id) REFERENCES public.x_import_runs(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.x_received_replies
    ADD CONSTRAINT x_received_replies_social_connection_id_fkey FOREIGN KEY (social_connection_id) REFERENCES public.social_connections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.x_received_replies
    ADD CONSTRAINT x_received_replies_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.x_reply_anchors
    ADD CONSTRAINT x_reply_anchors_social_connection_id_fkey FOREIGN KEY (social_connection_id) REFERENCES public.social_connections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.x_reply_anchors
    ADD CONSTRAINT x_reply_anchors_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

INSERT INTO public.ai_models (id, slug, name, description, version, is_disabled, provider, api_name, "order", reasoning_effort) VALUES (1, 'opus', 'Claude Opus 4.6', 'Opus 4.6 - Most capable model', '4.6', false, 'anthropic', 'claude-opus-4-6', 1, NULL);
INSERT INTO public.ai_models (id, slug, name, description, version, is_disabled, provider, api_name, "order", reasoning_effort) VALUES (3, 'minimax-m2-1', 'MiniMax M2.1', 'MiniMax M2.1 - Agentic with strong tool use', '2.1', false, 'minimax', 'minimax-m2.1', 3, NULL);
INSERT INTO public.ai_models (id, slug, name, description, version, is_disabled, provider, api_name, "order", reasoning_effort) VALUES (6, 'kimi-k', 'Kimi K2.5', 'Moonshot Kimi K2 - Advanced reasoning', '2.5', false, 'moonshotai', 'kimi-k2.5', 7, NULL);
INSERT INTO public.ai_models (id, slug, name, description, version, is_disabled, provider, api_name, "order", reasoning_effort) VALUES (8, 'gemini-flash', 'Gemini 3 Flash', 'Google Gemini 3.0 Flash - Fast and efficient', '3', true, 'google', 'gemini-3-flash-preview', 10, NULL);
INSERT INTO public.ai_models (id, slug, name, description, version, is_disabled, provider, api_name, "order", reasoning_effort) VALUES (2, 'sonnet', 'Claude Sonnet 5.5', 'Sonnet 5.5 - Fast and intelligent', '5.5', false, 'anthropic', 'claude-sonnet-5.5', 2, 'medium');
INSERT INTO public.ai_models (id, slug, name, description, version, is_disabled, provider, api_name, "order", reasoning_effort) VALUES (11, 'luna', 'GPT-6 Luna', 'OpenAI GPT-6 Luna - Fast and affordable', '6', false, 'openai', 'gpt-6-luna', 11, 'medium');
INSERT INTO public.ai_models (id, slug, name, description, version, is_disabled, provider, api_name, "order", reasoning_effort) VALUES (4, 'chatgpt', 'ChatGPT 6.2 Sol', 'OpenAI GPT-6.2 Sol', '6.2', false, 'openai', 'gpt-6.2-sol', 5, 'medium');
INSERT INTO public.ai_models (id, slug, name, description, version, is_disabled, provider, api_name, "order", reasoning_effort) VALUES (5, 'gemini-pro', 'Gemini 4 Neon', 'Google Gemini 4 Neon - Multimodal AI', '4', false, 'google', 'gemini-4-neon', 6, 'medium');
INSERT INTO public.ai_models (id, slug, name, description, version, is_disabled, provider, api_name, "order", reasoning_effort) VALUES (10, 'gemini-flash-lite', 'Gemini 3.5 Flash Lite', 'Google Gemini 3.5 Flash Lite - Fastest and cheapest', '3.5', true, 'openrouter', 'google/gemini-3.5-flash-lite', 3, NULL);
INSERT INTO public.ai_models (id, slug, name, description, version, is_disabled, provider, api_name, "order", reasoning_effort) VALUES (9, 'gemini-flash-3-5', 'Gemini 3.8 Flash', 'Google Gemini 3.8 Flash - Fast and efficient', '3.8', true, 'openrouter', 'google/gemini-3.8-flash', 4, NULL);
INSERT INTO public.ai_models (id, slug, name, description, version, is_disabled, provider, api_name, "order", reasoning_effort) VALUES (7, 'grok', 'Grok 4.7', 'Grok 4.7 - Advanced reasoning from xAI', '4.7', false, 'x-ai', 'grok-4.7', 8, 'medium');

INSERT INTO public.languages (id, slug, name, "order") VALUES (1, 'en', 'English', 1);
INSERT INTO public.languages (id, slug, name, "order") VALUES (2, 'zh', 'Chinese', 3);
INSERT INTO public.languages (id, slug, name, "order") VALUES (3, 'hi', 'Hindi', 4);
INSERT INTO public.languages (id, slug, name, "order") VALUES (4, 'es', 'Spanish', 5);
INSERT INTO public.languages (id, slug, name, "order") VALUES (5, 'fr', 'French', 6);
INSERT INTO public.languages (id, slug, name, "order") VALUES (6, 'ar', 'Arabic', 7);
INSERT INTO public.languages (id, slug, name, "order") VALUES (7, 'bn', 'Bengali', 8);
INSERT INTO public.languages (id, slug, name, "order") VALUES (8, 'pt', 'Portuguese', 9);
INSERT INTO public.languages (id, slug, name, "order") VALUES (9, 'ru', 'Russian', 10);
INSERT INTO public.languages (id, slug, name, "order") VALUES (10, 'ja', 'Japanese', 11);
INSERT INTO public.languages (id, slug, name, "order") VALUES (11, 'de', 'German', 12);
INSERT INTO public.languages (id, slug, name, "order") VALUES (12, 'ko', 'Korean', 13);
INSERT INTO public.languages (id, slug, name, "order") VALUES (13, 'vi', 'Vietnamese', 14);
INSERT INTO public.languages (id, slug, name, "order") VALUES (14, 'it', 'Italian', 15);
INSERT INTO public.languages (id, slug, name, "order") VALUES (15, 'tr', 'Turkish', 16);
INSERT INTO public.languages (id, slug, name, "order") VALUES (16, 'pl', 'Polish', 17);
INSERT INTO public.languages (id, slug, name, "order") VALUES (17, 'nl', 'Dutch', 18);
INSERT INTO public.languages (id, slug, name, "order") VALUES (18, 'th', 'Thai', 19);
INSERT INTO public.languages (id, slug, name, "order") VALUES (19, 'id', 'Indonesian', 20);
INSERT INTO public.languages (id, slug, name, "order") VALUES (20, 'uk', 'Ukrainian', 2);

INSERT INTO public.modes (id, slug, name, description, "order", admin_only) VALUES (5, 'auto', 'Auto', 'Automatically creates posts from your text, links, or other input. Add instructions for more control.', 0, false);
INSERT INTO public.modes (id, slug, name, description, "order", admin_only) VALUES (7, 'assistant', 'Assistant', 'Your social-media expert — ask about posting, growing an audience and how each platform works.', 5, false);

INSERT INTO public.post_styles (id, slug, name, description, "order") VALUES (1, 'funny', 'Funny', 'Humorous and entertaining content', 1);
INSERT INTO public.post_styles (id, slug, name, description, "order") VALUES (2, 'motivation', 'Motivation', 'Inspirational and motivational content', 2);
INSERT INTO public.post_styles (id, slug, name, description, "order") VALUES (3, 'lifestyle', 'Lifestyle', 'Lifestyle and personal content', 3);
INSERT INTO public.post_styles (id, slug, name, description, "order") VALUES (4, 'advice', 'Advice', 'Tips and advice content', 4);
INSERT INTO public.post_styles (id, slug, name, description, "order") VALUES (5, 'useful', 'Useful', 'Practical and useful information', 5);
INSERT INTO public.post_styles (id, slug, name, description, "order") VALUES (6, 'hack', 'Hack', 'Life hacks and shortcuts', 6);

INSERT INTO public.social_media_platforms (id, slug, name, description, "order") VALUES (1, 'x', 'X/Twitter', 'Twitter/X platform', 1);
INSERT INTO public.social_media_platforms (id, slug, name, description, "order") VALUES (2, 'x-premium', 'X/Twitter Premium', 'Twitter/X Premium platform', 2);
INSERT INTO public.social_media_platforms (id, slug, name, description, "order") VALUES (3, 'threads', 'Threads', 'Meta Threads platform', 3);
INSERT INTO public.social_media_platforms (id, slug, name, description, "order") VALUES (4, 'linkedin', 'LinkedIn', 'Professional networking platform', 4);
INSERT INTO public.social_media_platforms (id, slug, name, description, "order") VALUES (5, 'facebook', 'Facebook', 'Meta Facebook platform', 5);

SELECT pg_catalog.setval('public.ai_models_id_seq', 11, true);

SELECT pg_catalog.setval('public.languages_id_seq', 20, true);

SELECT pg_catalog.setval('public.modes_id_seq', 7, true);

SELECT pg_catalog.setval('public.post_styles_id_seq', 6, true);

SELECT pg_catalog.setval('public.social_media_platforms_id_seq', 5, true);

