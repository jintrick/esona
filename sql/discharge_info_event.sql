-- 退所という出来事の日付。直近の有効な利用履歴が入所中なら日付は未定。
-- 行の内容は返さず、取り込み元の列だけを読む。
SELECT CASE
         WHEN r.date_e < DATE '3000-01-01' THEN r.date_e
       END AS event_date
FROM ktbl_riyorireki r
WHERE r.ptid = :ptid
  AND r.syurui_cd IN ('52', '22', '25')
  AND r.del_flg = 0
ORDER BY r.date_s DESC, r.rireki_id DESC
LIMIT 1;
