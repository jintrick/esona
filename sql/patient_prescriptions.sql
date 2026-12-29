-- ==============================================================================
-- i-MEDIC 利用者の処方薬の明細
-- ファイル名: patient_prescriptions.sql
--
-- 単独では実行できない。app/db の load_sql が prescriptions.cte.sql を前に付ける。
-- :ptid は NULL なら全利用者。開始日と終了日の遅いほうが :since_date より前の処方は返さない。
-- 開始日も終了日も無い処方は、読み取れないことを示すために返す。
-- ==============================================================================
SELECT *
FROM prescription
WHERE COALESCE(GREATEST(start_date, end_date), :since_date) >= :since_date
ORDER BY ptid, start_date,
         CASE category WHEN 'regular' THEN 1 WHEN 'temporary' THEN 2 ELSE 3 END,
         sinsatuymd, sinsatuid, orderid, length(bunpou), bunpou, lno;
