-- 通所連絡票（終了）の取り込み対象を、利用者IDと利用履歴IDの組でまとめて特定する。
-- :ptids と :record_ids は同じ長さの配列で、同じ位置どうしが1組になる。
-- デイケアカレンダーに表示されない終了（削除済み・3000-01-01・要介護と要支援の切り替わり）は除外する。
SELECT
    r.ptid,
    r.rireki_id::text AS record_id,
    r.date_e,
    r.end_reson
FROM ktbl_riyorireki r
WHERE r.syurui_cd IN ('16', '66')
  AND r.del_flg = 0
  AND r.date_e < DATE '3000-01-01'
  AND (r.ptid::text, r.rireki_id::text) IN (
      SELECT unnest(CAST(:ptids AS text[])), unnest(CAST(:record_ids AS text[]))
  )
  AND NOT EXISTS (
      SELECT 1
      FROM ktbl_riyorireki nxt
      WHERE nxt.ptid = r.ptid
        AND nxt.del_flg = 0
        AND nxt.syurui_cd IN ('16', '66')
        AND nxt.syurui_cd <> r.syurui_cd
        AND nxt.date_s >= r.date_e
        AND nxt.date_s <= r.date_e + 1
  );
