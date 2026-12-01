-- Accessの入所日時と取消状態に一致するi-MEDICの入所・SS利用履歴を探す。
WITH requested AS (
    SELECT *
    FROM unnest(:ptids::bigint[], :admission_dates::date[], :cancelled::boolean[])
        AS request(ptid, admission_date, is_cancelled)
)
SELECT
    requested.ptid,
    requested.admission_date,
    requested.is_cancelled,
    history.rireki_id::text AS record_id
FROM requested
JOIN ktbl_riyorireki history
  ON history.ptid = requested.ptid
 AND history.date_s = requested.admission_date
 AND history.del_flg = CASE WHEN requested.is_cancelled THEN 1 ELSE 0 END
 AND history.syurui_cd IN ('22', '25', '52');
