-- 通所連絡票（開始）の取り込み対象を、利用者IDと利用履歴IDの組でまとめて特定する。
-- :ptids と :record_ids は同じ長さの配列で、同じ位置どうしが1組になる。
SELECT
    r.ptid,
    r.rireki_id::text AS record_id,
    r.syurui_cd,
    r.date_s,
    (r.del_flg <> 0) AS is_cancelled
FROM ktbl_riyorireki r
WHERE r.syurui_cd IN ('16', '66')
  AND (r.ptid::text, r.rireki_id::text) IN (
      SELECT unnest(CAST(:ptids AS text[])), unnest(CAST(:record_ids AS text[]))
  );
