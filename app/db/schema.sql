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
    icon_192   bytea,
    icon_512   bytea,
    icon_svg   bytea,
    version    bigint      NOT NULL DEFAULT 0,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT page_icon_format_check CHECK (
        (icon_svg IS NOT NULL AND icon_192 IS NULL AND icon_512 IS NULL)
        OR (icon_svg IS NULL AND icon_192 IS NOT NULL AND icon_512 IS NOT NULL)
    )
);

-- デイケア休み連絡の処理の記録。i-MEDIC の経過記録1件につき1行（一意キーは i-MEDIC の記録の一意キー）。
-- 行は削除しない（削除すると版が 0 に戻り、古い画面からの操作を見逃すため）。
-- 内容の列は、最後に処理した時点の記録の内容（元の本文を、i-MEDIC で消されたあとも表示するため）。
-- checked_at が NULL の行は、未処理に戻したことを表す。cancel_checked_at は、記録が無くなったことの処理。
CREATE TABLE IF NOT EXISTS daycare_absence_check (
    kikan_cd             text        NOT NULL,
    ptid                 bigint      NOT NULL,
    jigyosyo_no          text        NOT NULL,
    syurui_cd            text        NOT NULL,
    keikakiroku_no       bigint      NOT NULL,
    st_no                bigint      NOT NULL,
    version              bigint      NOT NULL DEFAULT 1,
    kisai_date           date        NOT NULL,
    kisai_time           text,
    body                 text        NOT NULL,
    writer_name          text,
    resident_name        text,
    resident_number      text,
    checked_at           timestamptz,
    operator_id          text,
    operator_name        text,
    cancel_checked_at    timestamptz,
    cancel_operator_id   text,
    cancel_operator_name text,
    PRIMARY KEY (kikan_cd, ptid, jigyosyo_no, syurui_cd, keikakiroku_no, st_no),
    CONSTRAINT daycare_absence_check_cancel_after_check
        CHECK (cancel_checked_at IS NULL OR checked_at IS NOT NULL)
);

-- ホームの業務グループ（app/home_groups.py）。システム課は固定なので、行を持たない。
-- 初期値は、この表が無い起動でだけ登録する（app/db/migrations.py の initialize_schema）。
CREATE TABLE IF NOT EXISTS home_group (
    id       bigserial PRIMARY KEY,
    name     text      NOT NULL,
    position integer   NOT NULL,
    UNIQUE (position) DEFERRABLE INITIALLY DEFERRED
);

-- item_key は app/home_items.py の項目のキー。一覧に無いキーも消さない。
CREATE TABLE IF NOT EXISTS home_group_item (
    group_id bigint NOT NULL REFERENCES home_group (id) ON DELETE CASCADE,
    item_key text   NOT NULL,
    PRIMARY KEY (group_id, item_key)
);

-- 利用者一覧の対象（app/resident_targets.py）。部署名からは推定しない。
CREATE TABLE IF NOT EXISTS home_group_resident_target (
    group_id   bigint NOT NULL REFERENCES home_group (id) ON DELETE CASCADE,
    target_key text   NOT NULL,
    PRIMARY KEY (group_id, target_key)
);

-- グループの設定全体の版（docs/adr/0021）。
CREATE TABLE IF NOT EXISTS home_group_settings (
    id      smallint PRIMARY KEY CHECK (id = 1),
    version bigint   NOT NULL DEFAULT 1
);

-- 毎週固定のリハ送迎の設定（app/rehab_transport.py）。帳票ではない。weekday は ISO の曜日番号（1 が月曜）。
-- 初期値は、この表が無い起動でだけ登録する（app/db/migrations.py の initialize_schema）。
CREATE TABLE IF NOT EXISTS rehab_transport (
    id             bigserial PRIMARY KEY,
    weekday        smallint  NOT NULL CHECK (weekday BETWEEN 1 AND 7),
    departure_time time      NOT NULL,
    purpose        text      NOT NULL,
    resident_text  text
);

-- リハ送迎の設定全体の版（docs/adr/0021）。
CREATE TABLE IF NOT EXISTS rehab_transport_settings (
    id      smallint PRIMARY KEY CHECK (id = 1),
    version bigint   NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS home_intro_settings (
    id smallint PRIMARY KEY CHECK (id = 1),
    version bigint NOT NULL DEFAULT 1,
    description text
);
