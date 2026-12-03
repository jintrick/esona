-- 入所連絡票の取り込み対象を、利用者IDと利用履歴IDの組でまとめて特定する。
-- :ptids と :record_ids は同じ長さの配列で、同じ位置どうしが1組になる。
SELECT
    ptid,
    rireki_id::text AS record_id,
    admission_category,
    is_cancelled,
    date_s,
    to_char(time_s, 'HH24:MI') AS admission_time,
    discharge_date,
    to_char(discharge_time, 'HH24:MI') AS discharge_time,
    room_name,
    before_kbn,
    before_kkn_name
FROM admission_records
WHERE (ptid::text, rireki_id::text) IN (
    SELECT unnest(CAST(:ptids AS text[])), unnest(CAST(:record_ids AS text[]))
);
