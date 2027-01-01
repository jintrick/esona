-- デイケアカレンダー。表示月の通所リハ（16）・介護予防通所リハ（66）の開始・終了予定（有効のみ）を i-MEDIC から都度読む。
-- 要介護と要支援の切り替わり（終了日の当日または翌日に異なる syurui_cd で次の利用が始まる場合）は利用継続として開始・終了ともに出さない。
WITH daycare_records AS (
    SELECT
        r.ptid,
        r.rireki_id,
        r.syurui_cd,
        r.date_s,
        r.date_e
    FROM ktbl_riyorireki r
    WHERE r.syurui_cd IN ('16', '66')
      AND r.del_flg = 0
),
events AS (
    SELECT
        d.ptid,
        d.rireki_id,
        'start'::text AS event_type,
        d.date_s AS calendar_date
    FROM daycare_records d
    WHERE d.date_s >= :start_date
      AND d.date_s < :end_date
      AND NOT EXISTS (
          SELECT 1
          FROM daycare_records prev
          WHERE prev.ptid = d.ptid
            AND prev.syurui_cd <> d.syurui_cd
            AND prev.date_e < DATE '3000-01-01'
            AND d.date_s >= prev.date_e
            AND d.date_s <= prev.date_e + 1
      )
    UNION ALL
    SELECT
        d.ptid,
        d.rireki_id,
        'end'::text AS event_type,
        d.date_e AS calendar_date
    FROM daycare_records d
    WHERE d.date_e < DATE '3000-01-01'
      AND d.date_e >= :start_date
      AND d.date_e < :end_date
      AND NOT EXISTS (
          SELECT 1
          FROM daycare_records nxt
          WHERE nxt.ptid = d.ptid
            AND nxt.syurui_cd <> d.syurui_cd
            AND nxt.date_s >= d.date_e
            AND nxt.date_s <= d.date_e + 1
      )
)
SELECT
    e.ptid,
    e.rireki_id,
    e.event_type,
    e.calendar_date,
    COALESCE(NULLIF(BTRIM(p.pt_name), ''), '') AS resident_name
FROM events e
JOIN tbl_ptinf p ON p.ptid = e.ptid
ORDER BY e.calendar_date, CASE e.event_type WHEN 'start' THEN 0 ELSE 1 END, e.ptid, e.rireki_id;
