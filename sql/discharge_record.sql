-- 退所連絡票の取り込み対象。有効な長期入所の退所1件と、退所日に入っていた病床の病棟を i-MEDIC から読む。
-- 条件は退所カレンダー（calendar_discharges.sql）と同じ。
SELECT
    r.date_e AS discharge_date,
    to_char(r.time_e, 'HH24:MI') AS discharge_time,
    r.next_kbn,
    NULLIF(BTRIM(r.next_kkn_name), '') AS next_facility,
    ward.byoutou_name
FROM ktbl_riyorireki r
LEFT JOIN LATERAL (
    -- 後から別の病棟へ入り直しても変わらないよう、今の病床ではなく退所日の病床を読む。
    SELECT m.byoutou_name
    FROM tbl_bedj b
    JOIN tbl_byoutou_m m ON m.byoutou_id = b.byoutou_id
    WHERE b.ptid = r.ptid
      AND b.rec_sts = '0'
      AND b.byoutou_id > 0
      AND b.ent_date <= r.date_e
      AND b.out_date >= r.date_e
    ORDER BY b.ent_date DESC, b.bed_ymd DESC, b.ioid DESC, b.io_seq DESC
    LIMIT 1
) ward ON TRUE
WHERE r.ptid = :ptid
  AND r.rireki_id::text = :record_id
  AND r.syurui_cd = '52'
  AND r.del_flg = 0
  AND r.date_e < DATE '3000-01-01';
