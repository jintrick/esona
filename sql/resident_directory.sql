-- ==============================================================================
-- 利用者選択用の一覧（台帳の全員。在所中の方 → 退所済みの方 の順）
-- ファイル名: resident_directory.sql
--
-- 利用者選択の部品（ID・フリガナで探す／フロアの一覧から選ぶ）が使う。読み取り専用（SELECTのみ）。
--   在所中 : 現在のベッド配置がある方。病棟・居室・ベッド順。
--   退所済み: それ以外の方。直近の退所日の新しい順（入退所の記録が無い方は最後）。
-- 在所中の判定と並び順は sql/active_residents_roster.sql（検証済み）と同じ。
-- ==============================================================================

WITH resident_number AS (
    SELECT ptid,
           CASE WHEN COUNT(DISTINCT NULLIF(BTRIM(pt_num), '')) = 1
                THEN MIN(NULLIF(BTRIM(pt_num), '')) END AS resident_number
    FROM tbl_ptcnv
    GROUP BY ptid
),
latest_bed AS (
    SELECT ptid, byoutou_id, room_id, bed_id,
           ROW_NUMBER() OVER (PARTITION BY ptid ORDER BY ent_date DESC, ioid DESC, io_seq DESC) AS rn
    FROM tbl_bedj
    WHERE rec_sts = '0' AND out_date >= DATE '3000-01-01' AND byoutou_id > 0 AND bed_id <> ''  -- 退床していない印は 3000-01-01
),
latest_inout AS (
    -- 直近の入所の記録（在所中なら io_ymd2 = 3000-01-01）
    SELECT ptid, io_nyuin_ymd, io_ymd2,
           ROW_NUMBER() OVER (PARTITION BY ptid ORDER BY io_ymd1 DESC, ioid DESC, io_seq DESC) AS rn
    FROM tbl_inout
    WHERE rec_sts = '0' AND io_kbn = '0'
)
SELECT
    p.ptid,
    resident_number.resident_number,
    p.pt_name,
    p.pt_kana,
    p.creymd AS registration_date,
    date_part('year', age(CURRENT_DATE, p.pt_birthday))::int AS age,
    p.pt_sex AS sex_code,
    (bed.ptid IS NOT NULL)                    AS in_residence,
    byo.byoutou_name,
    rm.room_name                              AS room_no,
    bm.bed_name                               AS bed_no,
    CASE WHEN bed.ptid IS NOT NULL THEN io.io_nyuin_ymd END AS admission_date,
    CASE WHEN bed.ptid IS NULL AND io.io_ymd2 < DATE '3000-01-01' THEN io.io_ymd2 END AS discharge_date
FROM tbl_ptinf p
LEFT JOIN resident_number ON resident_number.ptid = p.ptid
LEFT JOIN latest_bed bed ON bed.ptid = p.ptid AND bed.rn = 1
LEFT JOIN latest_inout io ON io.ptid = p.ptid AND io.rn = 1
LEFT JOIN tbl_byoutou_m byo ON bed.byoutou_id = byo.byoutou_id
LEFT JOIN tbl_room_m rm ON bed.byoutou_id = rm.byoutou_id AND bed.room_id = rm.room_id::text
LEFT JOIN tbl_bed_m bm ON bed.bed_id = bm.bed_id::text
ORDER BY (bed.ptid IS NULL),                  -- 在所中を先に
         bed.byoutou_id, rm.room_name, bm.bed_name,
         io.io_ymd2 DESC NULLS LAST,          -- 退所済みは、退所日の新しい順
         p.ptid;
