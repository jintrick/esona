-- Classify Access admission keys against same-day i-MEDIC history without losing non-matches.
WITH requested AS (
    SELECT *
    FROM unnest(:ptids::bigint[], :admission_dates::date[], :cancelled::boolean[])
        AS request(ptid, admission_date, is_cancelled)
)
SELECT
    requested.ptid,
    requested.admission_date,
    requested.is_cancelled,
    CASE
        WHEN history.same_day_count = 0 THEN 'no_same_day_record'
        WHEN history.target_type_count = 0 THEN 'unsupported_record_type'
        WHEN history.matching_cancel_count = 0 THEN 'cancellation_state_mismatch'
        WHEN history.matching_cancel_count > 1 THEN 'multiple_candidates'
        ELSE 'matched'
    END AS match_status,
    history.matching_cancel_count AS candidate_count,
    history.record_ids
FROM requested
LEFT JOIN LATERAL (
    SELECT
        count(*) AS same_day_count,
        count(*) FILTER (WHERE history.syurui_cd IN ('22', '25', '52')) AS target_type_count,
        count(*) FILTER (
            WHERE history.syurui_cd IN ('22', '25', '52')
              AND history.del_flg = CASE WHEN requested.is_cancelled THEN 1 ELSE 0 END
        ) AS matching_cancel_count,
        array_agg(history.rireki_id::text ORDER BY history.rireki_id) FILTER (
            WHERE history.syurui_cd IN ('22', '25', '52')
              AND history.del_flg = CASE WHEN requested.is_cancelled THEN 1 ELSE 0 END
        ) AS record_ids
    FROM ktbl_riyorireki history
    WHERE history.ptid = requested.ptid
      AND history.date_s = requested.admission_date
) history ON true;
