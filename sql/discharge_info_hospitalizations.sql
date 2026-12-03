-- LIFE 科学的介護の救急搬送記録から、評価日が基準日以前の行にある日付だけを集計する。
-- 搬送日の集計範囲は、基準日を含む過去半年間とする。
WITH p AS (SELECT :ptid::numeric AS ptid, :as_of_date::date AS as_of_date),
assessments AS (
    SELECT life.ptid,
           life.emrgcy_hosptl_dt_01, life.emrgcy_hosptl_dt_02,
           life.emrgcy_hosptl_dt_03, life.emrgcy_hosptl_dt_04,
           life.emrgcy_hosptl_dt_05,
           CASE WHEN assessment.date_text ~ '^[0-9]{8}$'
                THEN to_date(assessment.date_text, 'YYYYMMDD') END AS evaluated_on
    FROM ktbl_life_kagaku_2024 life
    JOIN p ON p.ptid = life.ptid
    CROSS JOIN LATERAL (
        SELECT regexp_replace(COALESCE(life.evaluate_date, life.make_ymd)::text,
                              '[^0-9]', '', 'g') AS date_text
    ) assessment
    WHERE CASE WHEN assessment.date_text ~ '^[0-9]{8}$'
               THEN to_date(assessment.date_text, 'YYYYMMDD') END <= p.as_of_date
),
events AS (
    SELECT DISTINCT regexp_replace(COALESCE(hospital.event_date, '')::text, '[^0-9]', '', 'g') AS date_text
    FROM assessments life
    CROSS JOIN p
    CROSS JOIN LATERAL (VALUES
        (life.emrgcy_hosptl_dt_01), (life.emrgcy_hosptl_dt_02),
        (life.emrgcy_hosptl_dt_03), (life.emrgcy_hosptl_dt_04),
        (life.emrgcy_hosptl_dt_05)
    ) AS hospital(event_date)
    WHERE regexp_replace(COALESCE(hospital.event_date, '')::text, '[^0-9]', '', 'g') ~ '^[0-9]{8}$'
      AND regexp_replace(COALESCE(hospital.event_date, '')::text, '[^0-9]', '', 'g')
          BETWEEN to_char(p.as_of_date - INTERVAL '6 months', 'YYYYMMDD')
              AND to_char(p.as_of_date, 'YYYYMMDD')
)
SELECT count(*)::int AS hospitalization_count,
       min(to_date(date_text, 'YYYYMMDD')) AS hospitalization_from,
       NULL::date AS hospitalization_until
FROM events;
