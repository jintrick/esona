-- LIFE 科学的介護の救急搬送記録から、基準日を含む過去半年間だけを集計する。
WITH p AS (SELECT :ptid::numeric AS ptid, :as_of_date::date AS as_of_date),
events AS (
    SELECT DISTINCT regexp_replace(COALESCE(hospital.event_date, '')::text, '[^0-9]', '', 'g') AS date_text
    FROM ktbl_life_kagaku_2024 life
    JOIN p ON p.ptid = life.ptid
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
       max(to_date(date_text, 'YYYYMMDD')) AS hospitalization_until
FROM events;
