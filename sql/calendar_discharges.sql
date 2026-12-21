-- 退所カレンダー。表示月の長期入所退所予定（有効・取消済み）を i-MEDIC から都度読む。
SELECT
    r.ptid,
    r.rireki_id,
    r.date_e AS calendar_date,
    r.time_e AS discharge_time,
    (r.del_flg = 1) AS is_cancelled,
    COALESCE(NULLIF(BTRIM(p.pt_name), ''), '') AS resident_name
FROM ktbl_riyorireki r
JOIN tbl_ptinf p ON p.ptid = r.ptid
WHERE r.syurui_cd = '52'
  AND r.del_flg IN (0, 1)
  AND r.date_e < DATE '3000-01-01'
  AND r.date_e >= :start_date
  AND r.date_e < :end_date
ORDER BY r.date_e, r.time_e ASC NULLS LAST, r.ptid, r.rireki_id;
