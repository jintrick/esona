-- 入所SSカレンダー。表示月の入所・SS 記録だけを読み、i-MEDIC の最新状態を返す。
SELECT
    r.ptid,
    r.rireki_id,
    r.date_s AS calendar_date,
    r.time_s AS admission_time,
    r.admission_category,
    r.room_name,
    COALESCE(NULLIF(BTRIM(p.pt_name), ''), '') AS resident_name
FROM admission_records r
JOIN tbl_ptinf p ON p.ptid = r.ptid
WHERE r.date_s >= :start_date
  AND r.date_s < :end_date
ORDER BY r.date_s, r.time_s ASC NULLS LAST, r.ptid, r.rireki_id;
