-- ==============================================================================
-- 看護サマリー・介護サマリー 取り込み用SQL（利用者1名分・1行）
-- ファイル名: summary_import.sql
--
-- 使い方: アプリから ptid、as_of_date、as_of_strict を渡す。通常帳票では基準日を NULL にする。
-- 読み取り専用（SELECTのみ）。項目の根拠は docs/summary_field_mapping.md を参照。
--
-- 注意:
--  - 最新行を選んだ後で値を正規化する。値の範囲で行を先に落とさない。
--  - 選択順と返却する記録日は同じ record_date 式を使う。
-- ==============================================================================

WITH p AS (
    SELECT :ptid::numeric AS ptid, :as_of_date::date AS as_of_date,
           :as_of_strict::boolean AS as_of_strict
),
-- 寝たきり度（区分35）・認知度（区分36）: 開始日の新しいもの
jiritu AS (
    SELECT jiritu_kbn, jiritu_cd, name_data, record_date, record_present
    FROM (
        SELECT candidate.*,
               row_number() OVER (
                   PARTITION BY jiritu_kbn ORDER BY record_date DESC NULLS LAST, seq DESC
               ) AS record_rank
        FROM (
            SELECT j.jiritu_kbn, j.jiritu_cd, n.name_data,
                   j.st_ymd AS record_date, true AS record_present, j.seq
            FROM ktbl_ptjiritu j
            JOIN p ON p.ptid = j.ptid
            LEFT JOIN ktbl_name_m n
                   ON n.name_kbn::text = j.jiritu_kbn::text AND n.name_cd::text = j.jiritu_cd::text
            WHERE j.jiritu_kbn IN (35, 36)
              AND (p.as_of_date IS NULL OR j.st_ymd <= p.as_of_date)
        ) candidate
    ) ranked
    WHERE record_rank = 1
),
-- 要介護認定: 認定日の新しいもの
nintei AS (
    SELECT h.kaigodo, h.nintei_date, h.st_date, h.end_date
    FROM ktbl_pthkninf h
    JOIN p ON p.ptid = h.ptid
    WHERE p.as_of_date IS NULL OR NOT p.as_of_strict OR (
        h.sakjokbn::text IS DISTINCT FROM '1'
        AND h.st_date <= p.as_of_date
        AND COALESCE(h.end_date, DATE '3000-01-01') >= p.as_of_date
    )
    ORDER BY h.st_date DESC NULLS LAST, h.nintei_date DESC NULLS LAST
    LIMIT 1
),
-- 施設コード。i-MEDIC の多くのテーブルは (kikan_cd, ptid, ...) の順でインデックスが張られているため、
-- kikan_cd を条件に含めないとインデックスを全走査してしまう。値は固定で書かず、施設マスタから引く。
kikan AS (
    SELECT kikan_cd FROM tbl_kikan_m
),
-- バイタル: 項目ごとの最新値（tbl_result.kensaid）
--   インデックス (ptid, jissiymd) を新しい順にたどり、項目ごとに最初の1件で打ち切る。
--   範囲は入力ミスと思われる外れ値を除くためのもの。
vital AS (
    SELECT k.kensaid, v.result, v.record_date, v.jissitime
    FROM (VALUES ('900000001'),   -- 最高血圧
                 ('900000002'),   -- 最低血圧
                 ('900000003'),   -- 体温
                 ('900000004'),   -- 脈拍
                 ('900000008')    -- 体重（推測）
         ) AS k(kensaid)
    CROSS JOIN p
    CROSS JOIN LATERAL (
        SELECT r.result, r.jissiymd AS record_date, r.jissitime
        FROM tbl_result r
        WHERE r.ptid = p.ptid
          AND r.kensaid::text = k.kensaid
          AND (p.as_of_date IS NULL OR r.jissiymd <= p.as_of_date)
        ORDER BY record_date DESC, r.jissitime DESC NULLS LAST, r.seq DESC
        LIMIT 1
    ) v
),
-- 身長: 栄養アセスメントとバイタル入力（kensaid 900000007）のうち、測定日が新しい方を使う。
--   バイタル入力の身長は入所時の1回きりのことが多く、単純に最新値を探すとその利用者の全履歴を
--   読むことになる。先に栄養アセスメントの最新値を取り、バイタル入力はそれより新しい日付の分だけ
--   探す（インデックス (ptid, jissiymd) の範囲検索で済む）。
body AS (
    SELECT b.height, b.jishi_date AS record_date, true AS record_present
    FROM etbl3_eiyo_ass_d b
    JOIN kikan ON kikan.kikan_cd = b.kikan_cd
    JOIN p ON p.ptid = b.ptid
    WHERE p.as_of_date IS NULL OR b.jishi_date <= p.as_of_date
    ORDER BY record_date DESC NULLS LAST, b.cre_date DESC, b.rireki_id DESC
    LIMIT 1
),
-- 体重: 身長と同じく、栄養アセスメントとバイタル入力のうち測定日が新しい方を使う（最後の SELECT で比較）。
body_weight AS (
    SELECT b.weight, b.jishi_date AS record_date, true AS record_present
    FROM etbl3_eiyo_ass_d b
    JOIN kikan ON kikan.kikan_cd = b.kikan_cd
    JOIN p ON p.ptid = b.ptid
    WHERE p.as_of_date IS NULL OR b.jishi_date <= p.as_of_date
    ORDER BY record_date DESC NULLS LAST, b.cre_date DESC, b.rireki_id DESC
    LIMIT 1
),
vital_height AS (
    SELECT CASE WHEN r.result ~ '^[0-9]+(\.[0-9]+)?$' THEN r.result::numeric END AS height,
           r.jissiymd AS record_date, true AS record_present
    FROM tbl_result r
    JOIN p ON p.ptid = r.ptid
    WHERE r.kensaid::text = '900000007'
      AND r.jissiymd > COALESCE((SELECT record_date FROM body), DATE '1900-01-01')
      AND (p.as_of_date IS NULL OR r.jissiymd <= p.as_of_date)
    ORDER BY record_date DESC, r.seq DESC
    LIMIT 1
),
spo2 AS (
    SELECT s.spo2, s.me_date AS record_date, s.me_time, true AS record_present
    FROM btbl_spo2 s
    JOIN p ON p.ptid = s.ptid
    WHERE s.torikesi_flg::text IS DISTINCT FROM '1'
      AND (p.as_of_date IS NULL OR s.me_date <= p.as_of_date)
    ORDER BY record_date DESC, s.me_time DESC NULLS LAST
    LIMIT 1
),
-- 最終入浴
nyuyoku AS (
    SELECT max(n.nydt) AS record_date,
           bool_or(true) AS record_present
    FROM btbl_nyuyoku n
    JOIN p ON p.ptid = n.ptid
    WHERE n.jissi = '○' AND n.torikesi_flg::text IS DISTINCT FROM '1'
      AND (p.as_of_date IS NULL OR n.nydt <= p.as_of_date)
),
-- 最終排便
--   btbl_haisetu2 は数GBあり、インデックスは (kikan_cd, ptid, kudt, sid)。
--   施設コードを条件に含め、最新の日 → その日の最新時刻 の2段で、必要な行だけを読む。
haiben AS (
    SELECT d.record_date, true AS record_present, t.kutime, t.ben_seijo, t.ben_ryo_cd
    FROM kikan
    CROSS JOIN p
    CROSS JOIN LATERAL (
        SELECT h.kudt AS record_date
        FROM btbl_haisetu2 h
        WHERE h.kikan_cd = kikan.kikan_cd AND h.ptid = p.ptid AND h.ben_kaisu > 0
          AND (p.as_of_date IS NULL OR h.kudt <= p.as_of_date)
        ORDER BY record_date DESC
        LIMIT 1
    ) d
    CROSS JOIN LATERAL (
        SELECT h.kutime, h.ben_seijo, h.ben_ryo_cd
        FROM btbl_haisetu2 h
        WHERE h.kikan_cd = kikan.kikan_cd AND h.ptid = p.ptid AND h.kudt = d.record_date AND h.ben_kaisu > 0
        ORDER BY h.kutime DESC NULLS LAST
        LIMIT 1
    ) t
    ORDER BY record_date DESC
    LIMIT 1
),
-- 褥瘡対策ケア計画（最新の評価）
--   syokuji/nyuyoku/koui: 2自立 1一部介助 0全介助
--   negaeri/zai/standup/ritsui: 3自立 2見守り 1一部介助 0全介助
--   omutu/portable_toilet: 1なし 2夜間のみ 3日中のみ 4終日
--   catheter, 部位: 0なし 1あり
jokuso AS (
    SELECT CASE WHEN dates.date_text ~ '^[0-9]{8}$' THEN to_date(dates.date_text, 'YYYYMMDD') END AS record_date,
           true AS record_present, j.jokuso_umu,
           j.senkotu, j.zakotu, j.bikotu, j.chokotu, j.daitensi, j.choubu, j.sonota, j.sonota_naiyo,
           j.syokuji, j.nyuyoku, j.koui, j.negaeri, j.zai, j.standup, j.ritsui,
           j.omutu, j.portable_toilet, j.catheter
    FROM ktbl_jokuso_care_r6 j
    JOIN kikan ON kikan.kikan_cd = j.kikan_cd
    JOIN p ON p.ptid = j.ptid
    CROSS JOIN LATERAL (SELECT regexp_replace(COALESCE(j.hyouka_ymd, j.make_ymd)::text, '[^0-9]', '', 'g') AS date_text) dates
    WHERE j.del_flg::text IS DISTINCT FROM '1'
      AND (p.as_of_date IS NULL OR (
          CASE WHEN dates.date_text ~ '^[0-9]{8}$' THEN to_date(dates.date_text, 'YYYYMMDD') END <= p.as_of_date
      ))
    ORDER BY record_date DESC NULLS LAST, j.make_ymd DESC, j.rireki_id DESC
    LIMIT 1
),
-- 排せつ支援計画（最新の評価）
--   adl_ben/adl_nyou: 2自立 1一部介助 0全介助 / omutsu/portable_toilet: 0なし 1夜間のみ 2日中のみ 3終日
haisetu_sien AS (
    SELECT CASE WHEN dates.date_text ~ '^[0-9]{8}$' THEN to_date(dates.date_text, 'YYYYMMDD') END AS record_date,
           true AS record_present, h.adl_ben, h.adl_nyou, h.adl_mimamori,
           h.omutsu, h.portable_toilet, h.catheter, h.koumon, h.toilet_yudo
    FROM ktbl_haisetu_sien_r6 h
    JOIN kikan ON kikan.kikan_cd = h.kikan_cd
    JOIN p ON p.ptid = h.ptid
    CROSS JOIN LATERAL (SELECT regexp_replace(COALESCE(h.hyouka_yma, h.make_ymd)::text, '[^0-9]', '', 'g') AS date_text) dates
    WHERE h.del_flg::text IS DISTINCT FROM '1'
      AND (p.as_of_date IS NULL OR (
          CASE WHEN dates.date_text ~ '^[0-9]{8}$' THEN to_date(dates.date_text, 'YYYYMMDD') END <= p.as_of_date
      ))
    ORDER BY record_date DESC NULLS LAST, h.make_ymd DESC, h.rireki_id DESC
    LIMIT 1
),
-- LIFE: リハビリテーション計画書（長谷川式・麻痺・拘縮・言語障害）
life_reha AS (
    SELECT CASE WHEN dates.date_text ~ '^[0-9]{8}$' THEN to_date(dates.date_text, 'YYYYMMDD') END AS record_date,
           true AS record_present,
           l.mmse_or_hdsr_flag, l.mmse_or_hdsr_status,
           l.paralysis_status, l.paralysis_notices,
           l.limit_joint_range_status, l.limit_joint_range_notices,
           l.alogia_dysarthria_status
    FROM ktbl_life_reha_plan_2024 l
    JOIN p ON p.ptid = l.ptid
    CROSS JOIN LATERAL (SELECT regexp_replace(COALESCE(l.evaluate_date, l.make_ymd)::text, '[^0-9]', '', 'g') AS date_text) dates
    WHERE p.as_of_date IS NULL OR (
        CASE WHEN dates.date_text ~ '^[0-9]{8}$' THEN to_date(dates.date_text, 'YYYYMMDD') END <= p.as_of_date
    )
    ORDER BY record_date DESC NULLS LAST, l.make_ymd DESC, l.make_time DESC
    LIMIT 1
),
-- LIFE: 長谷川式は HDS-R を選択した評価のうち最新のもの
life_hdsr AS (
    SELECT CASE WHEN dates.date_text ~ '^[0-9]{8}$' THEN to_date(dates.date_text, 'YYYYMMDD') END AS record_date,
           true AS record_present, l.mmse_or_hdsr_status
    FROM ktbl_life_reha_plan_2024 l
    JOIN p ON p.ptid = l.ptid
    CROSS JOIN LATERAL (SELECT regexp_replace(COALESCE(l.evaluate_date, l.make_ymd)::text, '[^0-9]', '', 'g') AS date_text) dates
    WHERE l.mmse_or_hdsr_flag::text = '3'
      AND (p.as_of_date IS NULL OR (
          CASE WHEN dates.date_text ~ '^[0-9]{8}$' THEN to_date(dates.date_text, 'YYYYMMDD') END <= p.as_of_date
      ))
    ORDER BY record_date DESC NULLS LAST, l.make_ymd DESC, l.make_time DESC
    LIMIT 1
),
-- LIFE: 科学的介護推進（義歯・とろみ・食事の形態）
life_kagaku AS (
    SELECT CASE WHEN dates.date_text ~ '^[0-9]{8}$' THEN to_date(dates.date_text, 'YYYYMMDD') END AS record_date,
           true AS record_present,
           l.denture, l.thicken, l.meal_form,
           l.diagnosis_of_dmnt_eval_1_1, l.diagnosis_of_dmnt_eval_2,
           l.diagnosis_of_dmnt_eval_3, l.diagnosis_of_dmnt_eval_6,
           l.emrgcy_hosptl_dt_01, l.emrgcy_hosptl_fv_01,
           l.emrgcy_hosptl_dt_02, l.emrgcy_hosptl_fv_02,
           l.emrgcy_hosptl_dt_03, l.emrgcy_hosptl_fv_03,
           l.emrgcy_hosptl_dt_04, l.emrgcy_hosptl_fv_04,
           l.emrgcy_hosptl_dt_05, l.emrgcy_hosptl_fv_05
    FROM ktbl_life_kagaku_2024 l
    JOIN p ON p.ptid = l.ptid
    CROSS JOIN LATERAL (SELECT regexp_replace(COALESCE(l.evaluate_date, l.make_ymd)::text, '[^0-9]', '', 'g') AS date_text) dates
    WHERE p.as_of_date IS NULL OR (
        CASE WHEN dates.date_text ~ '^[0-9]{8}$' THEN to_date(dates.date_text, 'YYYYMMDD') END <= p.as_of_date
    )
    ORDER BY record_date DESC NULLS LAST, l.make_ymd DESC, l.make_time DESC
    LIMIT 1
),
-- LIFE: 栄養・摂食嚥下（経腸栄養の有無）
life_eiyo AS (
    SELECT CASE WHEN dates.date_text ~ '^[0-9]{8}$' THEN to_date(dates.date_text, 'YYYYMMDD') END AS record_date,
           true AS record_present,
           l.is_nutrit_sply_mthd_enteral
    FROM ktbl_life_eiyo_enge_info_2024 l
    JOIN p ON p.ptid = l.ptid
    CROSS JOIN LATERAL (SELECT regexp_replace(COALESCE(l.implementation_date, l.make_ymd)::text, '[^0-9]', '', 'g') AS date_text) dates
    WHERE p.as_of_date IS NULL OR (
        CASE WHEN dates.date_text ~ '^[0-9]{8}$' THEN to_date(dates.date_text, 'YYYYMMDD') END <= p.as_of_date
    )
    ORDER BY record_date DESC NULLS LAST, l.make_ymd DESC, l.make_time DESC
    LIMIT 1
)
SELECT
    p.ptid,
    -- 自立度
    (SELECT name_data FROM jiritu WHERE jiritu_kbn = 35) AS netakiri_do,
    (SELECT name_data FROM jiritu WHERE jiritu_kbn = 36) AS ninchi_do,
    (SELECT record_date FROM jiritu WHERE jiritu_kbn = 35) AS netakiri_record_date,
    (SELECT record_date FROM jiritu WHERE jiritu_kbn = 36) AS ninchi_record_date,
    (SELECT record_present FROM jiritu WHERE jiritu_kbn = 35) AS netakiri_record_present,
    (SELECT record_present FROM jiritu WHERE jiritu_kbn = 36) AS ninchi_record_present,
    -- 要介護認定
    nintei.kaigodo            AS kaigodo_cd,
    nintei.nintei_date,
    nintei.st_date            AS nintei_from,
    nintei.end_date           AS nintei_to,
    -- 最終バイタル
    (SELECT result   FROM vital WHERE kensaid = '900000003') AS bt,
    (SELECT result   FROM vital WHERE kensaid = '900000001') AS bp_high,
    (SELECT result   FROM vital WHERE kensaid = '900000002') AS bp_low,
    (SELECT result   FROM vital WHERE kensaid = '900000004') AS pulse,
    (SELECT record_date FROM vital WHERE kensaid = '900000003') AS bt_date,
    (SELECT record_date FROM vital WHERE kensaid = '900000001') AS bp_high_date,
    (SELECT record_date FROM vital WHERE kensaid = '900000002') AS bp_low_date,
    (SELECT record_date FROM vital WHERE kensaid = '900000004') AS pulse_date,
    EXISTS (SELECT 1 FROM vital WHERE kensaid = '900000003') AS bt_present,
    EXISTS (SELECT 1 FROM vital WHERE kensaid = '900000001') AS bp_high_present,
    EXISTS (SELECT 1 FROM vital WHERE kensaid = '900000002') AS bp_low_present,
    EXISTS (SELECT 1 FROM vital WHERE kensaid = '900000004') AS pulse_present,
    (SELECT jissitime FROM vital WHERE kensaid = '900000003') AS bt_time,
    spo2.spo2,
    spo2.record_date          AS spo2_date,
    spo2.record_present      AS spo2_present,
    -- 身長・体重（バイタル入力分）
    CASE WHEN vital_height.record_present THEN vital_height.height ELSE body.height END AS height_cm,
    CASE WHEN vital_height.record_present THEN vital_height.record_date ELSE body.record_date END AS height_date,
    CASE WHEN vw.record_date IS NOT NULL AND (body_weight.record_date IS NULL OR vw.record_date >= body_weight.record_date)
         THEN CASE WHEN vw.result ~ '^[0-9]+(\.[0-9]+)?$' THEN vw.result::numeric END
         ELSE body_weight.weight END                                         AS weight_kg,
    CASE WHEN vw.record_date IS NOT NULL AND (body_weight.record_date IS NULL OR vw.record_date >= body_weight.record_date)
         THEN vw.record_date ELSE body_weight.record_date END                AS weight_date,
    (vital_height.record_present OR body.record_present) AS height_present,
    (vw.kensaid IS NOT NULL OR body_weight.record_present) AS weight_present,
    -- 入浴・排便
    nyuyoku.record_date AS last_bath_date,
    nyuyoku.record_date AS bath_record_date,
    nyuyoku.record_present AS bath_present,
    haiben.record_date AS stool_record_date,
    haiben.record_date   AS last_stool_date,
    haiben.record_present AS stool_present,
    haiben.ben_seijo          AS last_stool_form,
    haiben.ben_ryo_cd         AS last_stool_amount_cd,
    -- 褥瘡対策ケア計画
    jokuso.record_date        AS jokuso_record_date,
    jokuso.record_present AS jokuso_present,
    jokuso.record_date        AS jokuso_eval_date,
    jokuso.jokuso_umu         AS bedsore,
    jokuso.senkotu            AS bedsore_sacral,
    jokuso.choubu             AS bedsore_heel,
    jokuso.zakotu             AS bedsore_ischium,
    jokuso.bikotu             AS bedsore_coccyx,
    jokuso.chokotu            AS bedsore_iliac,
    jokuso.daitensi           AS bedsore_trochanter,
    jokuso.sonota             AS bedsore_other,
    jokuso.sonota_naiyo       AS bedsore_other_note,
    jokuso.syokuji            AS adl_meal,
    jokuso.nyuyoku            AS adl_bathe,
    jokuso.koui               AS adl_dressing,
    jokuso.negaeri            AS adl_turning_over,
    jokuso.zai                AS adl_sitting,
    jokuso.standup            AS adl_rising,
    jokuso.ritsui             AS adl_standing,
    -- 排せつ支援計画
    haisetu_sien.record_date      AS haisetu_record_date,
    haisetu_sien.record_present AS haisetu_present,
    haisetu_sien.record_date      AS haisetu_eval_date,
    haisetu_sien.omutsu          AS diaper,
    haisetu_sien.portable_toilet AS portable_toilet,
    haisetu_sien.catheter        AS urinary_catheter,
    haisetu_sien.adl_ben         AS adl_stool_control,
    haisetu_sien.adl_nyou        AS adl_urine_control,
    -- LIFE
    life_hdsr.mmse_or_hdsr_status       AS hdsr_score,
    life_hdsr.record_date               AS hdsr_record_date,
    life_hdsr.record_present           AS hdsr_record_present,
    life_hdsr.record_date               AS hdsr_date,
    life_reha.record_date               AS reha_record_date,
    life_reha.record_present           AS reha_present,
    life_reha.paralysis_status          AS paralysis,
    life_reha.paralysis_notices         AS paralysis_note,
    life_reha.limit_joint_range_status  AS contracture,
    life_reha.limit_joint_range_notices AS contracture_note,
    life_reha.alogia_dysarthria_status  AS speech_disorder,
    life_kagaku.record_date             AS kagaku_record_date,
    life_kagaku.record_present         AS kagaku_present,
    life_kagaku.denture                AS denture,
    life_kagaku.thicken                 AS thicken,
    life_kagaku.meal_form               AS meal_form_cd,
    life_kagaku.diagnosis_of_dmnt_eval_1_1 AS cognitive_recent_memory,
    life_kagaku.diagnosis_of_dmnt_eval_2 AS cognitive_orientation,
    life_kagaku.diagnosis_of_dmnt_eval_3 AS communication_ability,
    life_kagaku.diagnosis_of_dmnt_eval_6 AS cognitive_execution,
    life_kagaku.emrgcy_hosptl_dt_01 AS emergency_hospital_date_1,
    life_kagaku.emrgcy_hosptl_fv_01 AS emergency_hospital_reason_1,
    life_kagaku.emrgcy_hosptl_dt_02 AS emergency_hospital_date_2,
    life_kagaku.emrgcy_hosptl_fv_02 AS emergency_hospital_reason_2,
    life_kagaku.emrgcy_hosptl_dt_03 AS emergency_hospital_date_3,
    life_kagaku.emrgcy_hosptl_fv_03 AS emergency_hospital_reason_3,
    life_kagaku.emrgcy_hosptl_dt_04 AS emergency_hospital_date_4,
    life_kagaku.emrgcy_hosptl_fv_04 AS emergency_hospital_reason_4,
    life_kagaku.emrgcy_hosptl_dt_05 AS emergency_hospital_date_5,
    life_kagaku.emrgcy_hosptl_fv_05 AS emergency_hospital_reason_5,
    life_eiyo.is_nutrit_sply_mthd_enteral AS enteral_nutrition,
    life_eiyo.record_date               AS eiyo_record_date,
    life_eiyo.record_present           AS eiyo_present
FROM p
LEFT JOIN nintei      ON true
LEFT JOIN body        ON true
LEFT JOIN vital_height ON true
LEFT JOIN body_weight ON true
LEFT JOIN vital vw ON vw.kensaid = '900000008'
LEFT JOIN spo2        ON true
LEFT JOIN nyuyoku     ON true
LEFT JOIN haiben      ON true
LEFT JOIN jokuso      ON true
LEFT JOIN haisetu_sien ON true
LEFT JOIN life_reha   ON true
LEFT JOIN life_hdsr   ON true
LEFT JOIN life_kagaku ON true
LEFT JOIN life_eiyo   ON true;
