-- ==============================================================================
-- アクセス元の端末で、i-MEDIC を最後に操作した職員（1行。該当なしなら0行）
-- ファイル名: current_operator.sql
--
-- i-MEDIC の操作ログ sytbl_log には、画面の呼び出しや保存のたびに、日時・端末ID（コンピューター名）・
-- IPアドレス・職員ID・職員名が記録される。RemoteApp 経由でも、記録されるのは職員PCのIPと
-- コンピューター名（センターサーバーのものではない）。2026-11-16 に施設側が本番で確認。
--
-- ログインの記録ではなく「最後に操作した人」である点に注意。本人確認には使えない。
-- 記載者の初期値として使い、画面で直せるようにすること。
--
-- 使い方: psql  -v ip="'<client-ip>'" -v hours=12  を渡す。読み取り専用（SELECTのみ）。
--   ip   : アクセス元のIPアドレス
--   hours: 何時間前までの操作を「現在使っている人」とみなすか
-- 主キー (log_datetime, log_no) を新しい順にたどり、最初の1件で打ち切る。
-- ==============================================================================

SELECT l.user_id,
       COALESCE(NULLIF(l.user_name, ''), u.username) AS user_name,
       COALESCE(j.jobcd = 1, false) AS is_doctor,
       l.term_id,
       l.log_datetime,
       f.sub_kbn6 AS default_ward_id,      -- 職員マスタの「初期表示フロア」（病棟ID。tbl_byoutou_m.byoutou_id）
       f.sub_str6 AS default_ward_name     -- 同、病棟名（例: ３Fフロア）
FROM sytbl_log l
LEFT JOIN LATERAL (
    SELECT m.username, m.kjobcd, m.kikan_cd
    FROM tbl_user_m m
    WHERE m.userid = l.user_id
    ORDER BY m.sid DESC
    LIMIT 1
) u ON true
LEFT JOIN LATERAL (
    -- 職員の職種は施設ごとの職種マスタに照合する。jobcd=100等の大分類は医師判定に使わない。
    SELECT jm.jobcd
    FROM tbl_job_m jm
    WHERE jm.jobcd = u.kjobcd
      AND jm.kikan_cd = u.kikan_cd
      AND jm.ik_kbn = '1'
    LIMIT 1
) j ON true
LEFT JOIN LATERAL (
    -- 「初期表示フロア」は職員補助テーブル ktbl_user_sub の汎用欄6（sub_kbn6 / sub_str6）に入っている。
    SELECT b.sub_kbn6, b.sub_str6
    FROM ktbl_user_sub b
    WHERE b.userid = l.user_id AND COALESCE(b.sub_kbn6, '') <> ''
    ORDER BY b.upymd DESC NULLS LAST, b.uphms DESC NULLS LAST
    LIMIT 1
) f ON true
WHERE l.ip_addr = :ip
  AND l.log_datetime > now() - make_interval(hours => :hours)
  AND COALESCE(l.user_id, '') <> ''
ORDER BY l.log_datetime DESC, l.log_no DESC
LIMIT 1;
