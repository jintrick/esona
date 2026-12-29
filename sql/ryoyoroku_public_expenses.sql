-- 利用者1名分の、:today に有効な公費。負担者番号と受給者番号の両方が空の行は返さない。読み取り専用（SELECTのみ）。
SELECT
    k.hutansya   AS payer,
    k.jukyuusya  AS recipient
FROM ktbl_ptkohinf k
WHERE k.ptid = :ptid
  AND k.sakjokbn::text IS DISTINCT FROM '1'
  AND (k.kst_date IS NULL OR k.kst_date <= :today)
  AND (k.kend_date IS NULL OR k.kend_date >= :today)
  AND (BTRIM(COALESCE(k.hutansya, '')) <> '' OR BTRIM(COALESCE(k.jukyuusya, '')) <> '')
ORDER BY k.kst_date, k.dataflg, k.koh_rno;
