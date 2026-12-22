-- 独自データ用DB（アプリ専用）のテーブル定義。
-- i-MEDICのDBには一切作成しないこと。何度実行しても同じ結果になる。

CREATE TABLE IF NOT EXISTS nursing_care_assignment (
    weekday      smallint    NOT NULL CHECK (weekday BETWEEN 1 AND 7),
    ptid         bigint      NOT NULL,
    procedure_id smallint    NOT NULL CHECK (procedure_id BETWEEN 1 AND 13),
    saved_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (weekday, ptid, procedure_id)
);

CREATE TABLE IF NOT EXISTS nursing_care_schedule_save (
    weekday  smallint PRIMARY KEY CHECK (weekday BETWEEN 1 AND 7),
    saved_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS nursing_care_schedule_version (
    weekday smallint NOT NULL CHECK (weekday BETWEEN 1 AND 7),
    ward    text     NOT NULL,                         -- 看護処置状況のフロア名（DAILY_LOG_FLOORS のフロア名。病棟名ではない）
    version bigint   NOT NULL DEFAULT 0,
    PRIMARY KEY (weekday, ward)
);

INSERT INTO nursing_care_schedule_save (weekday, saved_at)
SELECT weekday, MAX(saved_at) FROM nursing_care_assignment GROUP BY weekday
ON CONFLICT (weekday) DO NOTHING;

CREATE TABLE IF NOT EXISTS summary (
    id              bigserial PRIMARY KEY,
    form_type       text        NOT NULL,
    ptid            bigint,                            -- 利用者の記録ならi-MEDICの利用者ID（tbl_ptinf.ptid）。フロアと日付の記録ならNULL
    subject_floor   text,                              -- フロアと日付の記録のフロア名
    subject_date    date,                              -- フロアと日付の記録の日付
    written_on      date,                              -- 記載日
    writer          text,                              -- 記載者
    field_values    jsonb       NOT NULL DEFAULT '{}', -- 入力値一式（項目キー → 値）
    field_provenance jsonb      NOT NULL DEFAULT '{}',
    imedic_snapshot jsonb       NOT NULL DEFAULT '{}', -- 保存時点でi-MEDICから取得した値（基本情報・病名など）
    origin          text        NOT NULL DEFAULT 'app' CONSTRAINT summary_origin_check
                    CHECK (origin IN ('app', 'access')),
    access_source_id text,
    external_record_ptid bigint,
    external_record_id text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    deleted_at      timestamptz
);

ALTER TABLE summary ADD COLUMN IF NOT EXISTS version bigint NOT NULL DEFAULT 1;

CREATE INDEX IF NOT EXISTS summary_ptid_idx ON summary (ptid, form_type, created_at DESC);

-- 上書き前の控え。summary を更新するたびに、更新前の内容を1行追加する。
CREATE TABLE IF NOT EXISTS summary_revision (
    id              bigserial PRIMARY KEY,
    summary_id      bigint      NOT NULL REFERENCES summary (id),
    written_on      date,
    writer          text,
    field_values    jsonb       NOT NULL,
    field_provenance jsonb      NOT NULL DEFAULT '{}',
    imedic_snapshot jsonb       NOT NULL,
    valid_from      timestamptz NOT NULL,              -- この内容が保存された時刻
    replaced_at     timestamptz NOT NULL DEFAULT now() -- 上書きされた時刻
);

CREATE INDEX IF NOT EXISTS summary_revision_summary_idx ON summary_revision (summary_id, replaced_at DESC);

CREATE TABLE IF NOT EXISTS wizard_session (
    wizard_id           text PRIMARY KEY,
    browser_session_id  text NOT NULL,
    form_type           text NOT NULL,
    payload             jsonb NOT NULL,
    updated_at          timestamptz NOT NULL DEFAULT now(),
    expires_at          timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS wizard_session_expires_idx ON wizard_session (expires_at);

CREATE TABLE IF NOT EXISTS page_icon (
    page_key   text        PRIMARY KEY,
    icon_192   bytea       NOT NULL,
    icon_512   bytea       NOT NULL,
    version    bigint      NOT NULL DEFAULT 0,
    updated_at timestamptz NOT NULL DEFAULT now()
);
