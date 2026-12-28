-- ==============================================================================
-- 体重推移表のカード・印刷用の取り込み（利用者ごとの全記録を、利用者と測定日の古い順に返す）
-- ファイル名: weight_history.sql
--
-- 体重    : tbl_result の 900000008 のうち、削除されていない行（del_flg = 1 を除く）で、
--           測定日（jissiymd）がある行。数値でない値と、:weight_min〜:weight_max の外の値は除く。
--           並びは利用者・測定日・測定時刻（無いものは先頭）・seq の古い順。同じ日の複数の記録も全部返す。
-- 栄養アセスメントの体重は使わない（施設管理からの転記。docs/summary_field_mapping.md 15章）。
-- 読み取り専用（SELECT のみ）。結果は保持せず、開くたびに読む。
-- ==============================================================================
SELECT
    r.ptid,
    r.jissiymd AS measured_on,
    r.result::numeric AS weight_kg
FROM tbl_result r
WHERE r.ptid = ANY(CAST(:ptids AS numeric[]))
  AND r.kensaid::text = '900000008'
  AND r.del_flg IS DISTINCT FROM 1
  AND r.jissiymd IS NOT NULL
  AND CASE WHEN r.result ~ '^[0-9]+(\.[0-9]+)?$' THEN r.result::numeric BETWEEN :weight_min AND :weight_max ELSE false END
ORDER BY r.ptid, r.jissiymd, r.jissitime NULLS FIRST, r.seq;
