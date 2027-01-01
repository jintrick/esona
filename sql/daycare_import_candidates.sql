-- Access「通所」の開始記録を i-MEDIC 利用履歴（syurui_cd 16・66）と照合する。
WITH requested AS (
    SELECT *
    FROM unnest(:ptids::bigint[], :start_dates::date[], :cancelled::boolean[])
        AS request(ptid, start_date, is_cancelled)
)
SELECT
    requested.ptid,
    requested.start_date,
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
        count(*) FILTER (WHERE history.syurui_cd IN ('16', '66')) AS target_type_count,
        count(*) FILTER (
            WHERE history.syurui_cd IN ('16', '66')
              AND CASE WHEN requested.is_cancelled THEN history.del_flg <> 0 ELSE history.del_flg = 0 END
        ) AS matching_cancel_count,
        array_agg(history.rireki_id::text ORDER BY history.rireki_id) FILTER (
            WHERE history.syurui_cd IN ('16', '66')
              AND CASE WHEN requested.is_cancelled THEN history.del_flg <> 0 ELSE history.del_flg = 0 END
        ) AS record_ids
    FROM ktbl_riyorireki history
    WHERE history.ptid = requested.ptid
      AND history.date_s = requested.start_date
) history ON true;
