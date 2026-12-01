-- 待機者の表示判定に使う、各利用者の最新の有効な入所・SS日。
SELECT ptid, max(date_s) AS latest_admission_date
FROM ktbl_riyorireki
WHERE ptid = ANY(:ptids)
  AND syurui_cd IN ('22', '25', '52')
  AND del_flg = 0
GROUP BY ptid;
