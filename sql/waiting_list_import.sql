-- 待機者登録時点で、それ以前に利用した有効な入所・SS履歴があるか調べる。
SELECT max(date_s) AS previous_admission_date
FROM ktbl_riyorireki
WHERE ptid = :ptid
  AND date_s < :as_of_date
  AND syurui_cd IN ('22', '25', '52')
  AND del_flg = 0;
