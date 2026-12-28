-- ==============================================================================
-- デイケア休み連絡の一覧用の取り込み（経過記録の記録ごとに1行）
-- ファイル名: daycare_absences.sql
--
-- 対象    : 通所リハ（syurui_cd = '16'）と介護予防通所リハ（'66'）の経過記録のうち、
--           削除されていない記録（del_flg = 0）で、記載日が :since 以降、
--           本文（kisai_comm）に :keyword を含むもの。位置とカッコは問わない。
-- 記載者  : 職員ID（kisai_user）を職員マスタ（tbl_user_m）で引いた氏名。一致しなければ NULL。
--           同じ職員ID が複数行あるときは sid の大きい方。
-- 利用者  : 氏名（tbl_ptinf）と、利用者ID（tbl_ptcnv.pt_num。1つに決まらなければ NULL）。
-- 読み取り専用（SELECT のみ）。結果は保持せず、開くたびに読む。
-- ==============================================================================
SELECT
    k.kikan_cd,
    k.ptid,
    k.jigyosyo_no,
    k.syurui_cd,
    k.keikakiroku_no,
    k.st_no,
    k.kisai_date,
    k.kisai_time,
    k.kisai_comm,
    u.username AS writer_name,
    p.pt_name AS resident_name,
    rn.resident_number
FROM ktbl_keikakiroku k
LEFT JOIN tbl_ptinf p ON p.ptid = k.ptid
LEFT JOIN LATERAL (
    SELECT CASE WHEN COUNT(DISTINCT NULLIF(BTRIM(c.pt_num), '')) = 1
                THEN MIN(NULLIF(BTRIM(c.pt_num), '')) END AS resident_number
    FROM tbl_ptcnv c
    WHERE c.ptid = k.ptid
) rn ON true
LEFT JOIN LATERAL (
    SELECT m.username
    FROM tbl_user_m m
    WHERE m.userid = k.kisai_user
    ORDER BY m.sid DESC
    LIMIT 1
) u ON true
WHERE k.syurui_cd IN ('16', '66')
  AND k.del_flg = 0
  AND k.kisai_date >= CAST(:since AS date)
  AND strpos(k.kisai_comm, :keyword) > 0;
