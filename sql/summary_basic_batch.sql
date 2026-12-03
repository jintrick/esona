-- 利用者の基本情報を、利用者ID・認定基準日・年齢基準日の組ごとにまとめて読む。
-- 1組分の読み方は summary_basic.sql と同じ（load_sql が本体を差し込む）。
-- :ptids、:as_of_dates、:as_of_stricts、:age_as_of_dates は同じ長さで、同じ位置どうしが1組になる。
SELECT k.key_ptid, k.key_as_of_date, b.*
FROM unnest(
    CAST(:ptids AS integer[]), CAST(:as_of_dates AS date[]),
    CAST(:as_of_stricts AS boolean[]), CAST(:age_as_of_dates AS date[])
) AS k(key_ptid, key_as_of_date, key_as_of_strict, key_age_as_of_date)
CROSS JOIN LATERAL (
__SUMMARY_BASIC__
) b
