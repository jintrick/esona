-- 利用者1名分の要介護度の認定履歴（新しい順）。取り消された認定は返さない。読み取り専用（SELECTのみ）。
-- 同じ開始日・認定日の行が複数あっても、そのまま全部返す。
SELECT
    (SELECT k.kaigodo_name FROM ktbl_kbngendo_m k
      WHERE k.kaigodo_cd::text = h.kaigodo::text LIMIT 1) AS care_level,
    h.nintei_date AS certified_on,
    h.st_date     AS starts_on,
    h.end_date    AS ends_on,
    h.bikou       AS note
FROM ktbl_pthkninf h
WHERE h.ptid = :ptid
  AND h.sakjokbn::text IS DISTINCT FROM '1'
ORDER BY h.st_date DESC NULLS LAST, h.nintei_date DESC NULLS LAST, h.hkn_no DESC;
