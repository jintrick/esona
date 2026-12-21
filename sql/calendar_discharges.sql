-- 退所カレンダー。表示月の長期入所退所予定（有効のみ）を i-MEDIC から都度読む。
SELECT
    r.ptid,
    r.rireki_id,
    r.date_e AS calendar_date,
    r.time_e AS discharge_time,
    COALESCE(NULLIF(BTRIM(p.pt_name), ''), '') AS resident_name
FROM ktbl_riyorireki r
JOIN tbl_ptinf p ON p.ptid = r.ptid
WHERE r.syurui_cd = '52'
  AND r.del_flg = 0
  AND r.date_e < DATE '3000-01-01'
  AND r.date_e >= :start_date
  AND r.date_e < :end_date
ORDER BY r.date_e, r.time_e ASC NULLS LAST, r.ptid, r.rireki_id;
