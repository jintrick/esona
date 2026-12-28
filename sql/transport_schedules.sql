-- 送迎予定表。有効な入所・SS の現在の入所日と退所日を i-MEDIC から都度読む。
-- 対象は、入所日か退所日が表示する期間内の予定と、:ptids と :record_ids の同じ位置どうしで指す予定。
-- 退所日の番兵値（3000-01-01 以降。在所中）は NULL にする。
SELECT
    r.ptid,
    r.rireki_id::text AS record_id,
    (r.syurui_cd IN ('22', '25')) AS is_short_stay,
    r.date_s AS admission_date,
    CASE WHEN r.date_e < DATE '3000-01-01' THEN r.date_e END AS discharge_date
FROM ktbl_riyorireki r
WHERE r.syurui_cd IN ('52', '22', '25')
  AND r.del_flg = 0
  AND (
      (r.date_s >= :start_date AND r.date_s < :end_date)
      OR (r.date_e >= :start_date AND r.date_e < :end_date AND r.date_e < DATE '3000-01-01')
      OR (r.ptid::text, r.rireki_id::text) IN (
          SELECT unnest(CAST(:ptids AS text[])), unnest(CAST(:record_ids AS text[]))
      )
  );
