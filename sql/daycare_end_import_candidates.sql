-- Access「通所」の終了記録を i-MEDIC 利用履歴（syurui_cd 16・66）と照合する。
-- デイケアカレンダーに表示される有効な終了（del_flg = 0、date_e < 3000-01-01、切り替わりでない）だけを対象とする。
WITH requested AS (
    SELECT *
    FROM unnest(:ptids::bigint[], :end_dates::date[])
        AS request(ptid, end_date)
)
SELECT
    requested.ptid,
    requested.end_date,
    false AS is_cancelled,
    CASE
        WHEN history.same_day_count = 0 THEN 'no_same_day_record'
        WHEN history.target_type_count = 0 THEN 'unsupported_record_type'
        WHEN history.matching_count = 0 THEN 'cancellation_state_mismatch'
        WHEN history.matching_count > 1 THEN 'multiple_candidates'
        ELSE 'matched'
    END AS match_status,
    history.matching_count AS candidate_count,
    history.record_ids
FROM requested
LEFT JOIN LATERAL (
    SELECT
        count(*) AS same_day_count,
        count(*) FILTER (WHERE history.syurui_cd IN ('16', '66')) AS target_type_count,
        count(*) FILTER (
            WHERE history.syurui_cd IN ('16', '66')
              AND history.del_flg = 0
              AND NOT EXISTS (
                  SELECT 1
                  FROM ktbl_riyorireki nxt
                  WHERE nxt.ptid = history.ptid
                    AND nxt.del_flg = 0
                    AND nxt.syurui_cd IN ('16', '66')
                    AND nxt.syurui_cd <> history.syurui_cd
                    AND nxt.date_s >= history.date_e
                    AND nxt.date_s <= history.date_e + 1
              )
        ) AS matching_count,
        array_agg(history.rireki_id::text ORDER BY history.rireki_id) FILTER (
            WHERE history.syurui_cd IN ('16', '66')
              AND history.del_flg = 0
              AND NOT EXISTS (
                  SELECT 1
                  FROM ktbl_riyorireki nxt
                  WHERE nxt.ptid = history.ptid
                    AND nxt.del_flg = 0
                    AND nxt.syurui_cd IN ('16', '66')
                    AND nxt.syurui_cd <> history.syurui_cd
                    AND nxt.date_s >= history.date_e
                    AND nxt.date_s <= history.date_e + 1
              )
        ) AS record_ids
    FROM ktbl_riyorireki history
    WHERE history.ptid = requested.ptid
      AND history.date_e = requested.end_date
      AND history.date_e < DATE '3000-01-01'
) history ON true;
