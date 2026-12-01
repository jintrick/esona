-- 入所連絡票の取り込み対象を利用者IDと利用履歴IDで特定する。
SELECT
    ptid,
    rireki_id,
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
WHERE ptid = :ptid
  AND rireki_id::text = :record_id;
