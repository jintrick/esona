-- ==============================================================================
-- 帳票表示用の利用者基本情報（利用者1名分・1行）
-- ファイル名: summary_basic.sql
--
-- 従来はi-MEDICが出力した療養録シートから参照していた項目。読み取り専用（SELECTのみ）。
-- アプリから ptid、as_of_date、as_of_strict、age_as_of_date を渡す。
-- 年齢基準日は通常 NULL（CURRENT_DATE）。基準日指定は退所時情報提供書だけが行う。
-- 厳密指定時は as_of_date を含む非取消認定だけを返す。
-- ==============================================================================

WITH latest_inout AS (
    -- 直近の入所（在所中なら io_ymd2 = 3000-01-01）
    SELECT io_nyuin_ymd, io_ymd2, ioid, io_ymd1 AS record_date
    FROM tbl_inout
    WHERE ptid = :ptid AND rec_sts = '0' AND io_kbn = '0'
    ORDER BY record_date DESC, ioid DESC, io_seq DESC
    LIMIT 1
),
resident_number AS (
    SELECT CASE WHEN COUNT(DISTINCT NULLIF(BTRIM(pt_num), '')) = 1
                THEN MIN(NULLIF(BTRIM(pt_num), '')) END AS resident_number
    FROM tbl_ptcnv
    WHERE ptid = :ptid
),
nintei AS (
    SELECT
        h.kaigodo,
        h.st_date,
        h.end_date,
        h.todoke,
        h.hokenja,
        h.hihokenja,
        CASE
            WHEN :as_of_date IS NULL THEN false
            ELSE h.st_date <= :as_of_date
             AND COALESCE(h.end_date, DATE '3000-01-01') >= :as_of_date
        END AS kaigodo_in_effect
    FROM ktbl_pthkninf h
    WHERE h.ptid = :ptid
      AND (NOT :as_of_strict OR (
          :as_of_date IS NOT NULL
          AND h.sakjokbn::text IS DISTINCT FROM '1'
          AND h.st_date <= :as_of_date
          AND COALESCE(h.end_date, DATE '3000-01-01') >= :as_of_date
      ))
    ORDER BY
        CASE
            WHEN :as_of_date IS NOT NULL
             AND h.st_date <= :as_of_date
             AND COALESCE(h.end_date, DATE '3000-01-01') >= :as_of_date
            THEN 0 ELSE 1
        END,
        h.st_date DESC NULLS LAST,
        h.nintei_date DESC NULLS LAST
    LIMIT 1
)
SELECT
    p.ptid,
    resident_number.resident_number,
    p.pt_name,
    p.pt_kana,
    p.pt_birthday,
    date_part('year', age(COALESCE(:age_as_of_date, CURRENT_DATE), p.pt_birthday))::int AS age,
    p.pt_sex AS sex_code,
    p.pt_adrs1                    AS address,
    p.pt_zip1                     AS zip,
    p.pt_tel1                     AS phone,
    nintei.hokenja                AS insurer_number,
    nintei.hihokenja              AS insured_number,
    (SELECT k.kaigodo_name FROM ktbl_kbngendo_m k
      WHERE k.kaigodo_cd::text = nintei.kaigodo::text LIMIT 1) AS kaigodo_name,
    nintei.kaigodo::text          AS kaigodo_cd,
    nintei.st_date                AS kaigodo_from,
    nintei.end_date               AS kaigodo_until,
    nintei.todoke                 AS care_application_date,
    nintei.kaigodo_in_effect,
    prof.kg1_name                 AS keyperson_name,
    z1.zokugara_nm                AS keyperson_relationship,
    prof.kg1_tel1                 AS keyperson_tel1,
    prof.kg1_tel2                 AS keyperson_tel2,
    (prof.kg1_flg::text = '1')    AS keyperson_primary_caregiver,
    io.io_nyuin_ymd               AS admission_date,
    CASE WHEN io.io_ymd2 < DATE '3000-01-01' THEN io.io_ymd2 END AS discharge_date,
    io.record_date                AS admission_record_date,
    io.record_date                AS discharge_record_date,
    io.ioid IS NOT NULL           AS admission_record_present,
    io.ioid IS NOT NULL           AS discharge_record_present,
    p.pt_memo1                    AS ledger_memo
FROM tbl_ptinf p
LEFT JOIN ktbl_ptprofile prof ON prof.ptid = p.ptid
LEFT JOIN ktbl_zokugara_m z1 ON prof.kg1_zoku = z1.zokugara_id
LEFT JOIN latest_inout io ON true
LEFT JOIN resident_number ON true
LEFT JOIN nintei ON true
WHERE p.ptid = :ptid;
