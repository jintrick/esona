-- ==============================================================================
-- 施設業務日誌 人数の取り込み用SQL（1フロア・1日分・1行）
-- ファイル名: daily_log_counts.sql
--
-- 使い方: アプリから :wards（そのフロアとして数える病棟名の配列）と :beddate（日付）を渡す。
-- 読み取り専用（SELECTのみ）。数え方は i-MEDIC 自身の業務日誌の定義（ktbl_nissi_m、syurui_cd = '99'）に合わせる。
--   在所者 : tbl_nyuin_kihon_d の beddate の行で、del_flg = 0、退所日の行（nyuutai_flg = '2'）を除く。
--   施設コードは施設マスタから引く（値は固定で書かない）。
-- ==============================================================================

WITH p AS (
    SELECT CAST(:beddate AS date) AS beddate, CAST(:wards AS text[]) AS wards
),
kikan AS (
    SELECT kikan_cd FROM tbl_kikan_m
),
-- そのフロアの病棟
floor_wards AS (
    SELECT b.kikan_cd, b.jigyosyo_no, b.byoutou_id
    FROM tbl_byoutou_m b
    JOIN kikan k ON k.kikan_cd = b.kikan_cd
    JOIN p ON b.byoutou_name = ANY(p.wards)
    WHERE b.ik_kbn = '1'
),
-- 当日の日次の行（フロアの内外とも。転入・転出で使う）
today AS (
    SELECT d.ptid, d.rireki_id, d.jigyosyo_no, d.kikan_cd, d.byoutou_id, d.tyoutan_flg, d.nyuutai_flg,
           d.beddate,
           EXISTS (
               SELECT 1 FROM floor_wards f
               WHERE f.kikan_cd = d.kikan_cd AND f.jigyosyo_no = d.jigyosyo_no AND f.byoutou_id = d.byoutou_id
           ) AS in_floor
    FROM tbl_nyuin_kihon_d d
    JOIN kikan k ON k.kikan_cd = d.kikan_cd
    JOIN p ON d.beddate = p.beddate
    WHERE d.del_flg = 0
),
-- そのフロアの在所者（退所日の行を除く）
r AS (
    SELECT t.*, i.pt_sex
    FROM today t
    JOIN tbl_ptinf i ON i.ptid = t.ptid
    WHERE t.in_floor AND t.nyuutai_flg <> '2'
),
-- 要介護度: 日付に有効な認定
care AS (
    SELECT r.ptid,
           bool_or(h.kaigodo = '12') AS s1, bool_or(h.kaigodo = '13') AS s2,
           bool_or(h.kaigodo = '21') AS c1, bool_or(h.kaigodo = '22') AS c2,
           bool_or(h.kaigodo = '23') AS c3, bool_or(h.kaigodo = '24') AS c4,
           bool_or(h.kaigodo = '25') AS c5,
           bool_or(h.kaigodo IN ('12', '13', '21', '22', '23', '24', '25')) AS any_level
    FROM r
    JOIN ktbl_pthkninf h ON h.ptid = r.ptid AND h.kikan_cd = r.kikan_cd
    JOIN p ON h.styuko_date <= p.beddate AND h.yuko_date >= p.beddate
    GROUP BY r.ptid
),
-- 寝たきり度（区分35）・認知度（区分36）: 日付に有効な行
jiritu AS (
    SELECT r.ptid, j.jiritu_kbn, j.jiritu_cd
    FROM r
    JOIN ktbl_ptjiritu j ON j.ptid = r.ptid
    JOIN p ON j.st_ymd <= p.beddate AND j.en_ymd >= p.beddate
    WHERE j.jiritu_kbn IN (35, 36)
),
-- 救護区分: 日付以前の最新の記録（作成日が最新、同じ日なら作成番号が最大）
rescue AS (
    SELECT DISTINCT ON (q.ptid) q.ptid, q.profile_cmt
    FROM tbl_profile2 q
    JOIN r ON r.ptid = q.ptid AND r.kikan_cd = q.kikan_cd
    JOIN p ON q.sakusei_ymd <= p.beddate
    WHERE q.profile_syubetu = 0 AND q.profile_kbn = 508 AND q.profileb_id = 508 AND q.profile_id = 7466
    ORDER BY q.ptid, q.sakusei_ymd DESC, q.sakusei_no DESC
),
-- 前日の日次の行（転入・転出で使う）
yesterday AS (
    SELECT d.ptid, d.rireki_id, d.jigyosyo_no, d.kikan_cd,
           EXISTS (
               SELECT 1 FROM floor_wards f
               WHERE f.kikan_cd = d.kikan_cd AND f.jigyosyo_no = d.jigyosyo_no AND f.byoutou_id = d.byoutou_id
           ) AS in_floor
    FROM tbl_nyuin_kihon_d d
    JOIN kikan k ON k.kikan_cd = d.kikan_cd
    JOIN p ON d.beddate = p.beddate - 1
    WHERE d.del_flg = 0 AND d.nyuutai_flg <> '2'
)
SELECT
    (SELECT count(*) FROM r) AS total,
    (SELECT count(*) FROM r WHERE tyoutan_flg = '1' AND pt_sex = '1') AS admit_male,
    (SELECT count(*) FROM r WHERE tyoutan_flg = '1' AND pt_sex = '2') AS admit_female,
    (SELECT count(*) FROM r WHERE tyoutan_flg = '2' AND pt_sex = '1') AS stay_male,
    (SELECT count(*) FROM r WHERE tyoutan_flg = '2' AND pt_sex = '2') AS stay_female,
    (SELECT count(*) FROM care WHERE s1) AS care_support1,
    (SELECT count(*) FROM care WHERE s2) AS care_support2,
    (SELECT count(*) FROM care WHERE c1) AS care_level1,
    (SELECT count(*) FROM care WHERE c2) AS care_level2,
    (SELECT count(*) FROM care WHERE c3) AS care_level3,
    (SELECT count(*) FROM care WHERE c4) AS care_level4,
    (SELECT count(*) FROM care WHERE c5) AS care_level5,
    (SELECT count(*) FROM r) - (SELECT count(*) FROM care WHERE any_level) AS care_applying,
    (SELECT count(*) FROM today WHERE in_floor AND nyuutai_flg IN ('1', '3')) AS moved_in_facility,
    (SELECT count(*) FROM today WHERE in_floor AND nyuutai_flg IN ('2', '3')) AS moved_out_facility,
    (SELECT count(*) FROM r
      WHERE EXISTS (SELECT 1 FROM yesterday y WHERE y.kikan_cd = r.kikan_cd AND y.ptid = r.ptid
                    AND y.rireki_id = r.rireki_id AND y.jigyosyo_no = r.jigyosyo_no AND NOT y.in_floor)) AS transfer_in,
    (SELECT count(*) FROM today t
      WHERE NOT t.in_floor AND t.nyuutai_flg <> '2'
        AND EXISTS (SELECT 1 FROM yesterday y WHERE y.kikan_cd = t.kikan_cd AND y.ptid = t.ptid
                    AND y.rireki_id = t.rireki_id AND y.jigyosyo_no = t.jigyosyo_no AND y.in_floor)) AS transfer_out,
    (SELECT count(*) FROM rescue WHERE profile_cmt = '担送') AS rescue_stretcher,
    (SELECT count(*) FROM rescue WHERE profile_cmt = '護送') AS rescue_wheelchair,
    (SELECT count(*) FROM rescue WHERE profile_cmt = '独歩') AS rescue_walking,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 35 AND jiritu_cd = 2) AS bedridden_j1,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 35 AND jiritu_cd = 3) AS bedridden_j2,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 35 AND jiritu_cd = 4) AS bedridden_a1,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 35 AND jiritu_cd = 5) AS bedridden_a2,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 35 AND jiritu_cd = 6) AS bedridden_b1,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 35 AND jiritu_cd = 7) AS bedridden_b2,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 35 AND jiritu_cd = 8) AS bedridden_c1,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 35 AND jiritu_cd = 9) AS bedridden_c2,
    (SELECT count(*) FROM r
      WHERE NOT EXISTS (SELECT 1 FROM jiritu j WHERE j.ptid = r.ptid AND j.jiritu_kbn = 36)
         OR EXISTS (SELECT 1 FROM jiritu j WHERE j.ptid = r.ptid AND j.jiritu_kbn = 36 AND j.jiritu_cd = 1)) AS dementia_none,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 36 AND jiritu_cd = 2) AS dementia_1,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 36 AND jiritu_cd = 3) AS dementia_2a,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 36 AND jiritu_cd = 4) AS dementia_2b,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 36 AND jiritu_cd = 5) AS dementia_3a,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 36 AND jiritu_cd = 6) AS dementia_3b,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 36 AND jiritu_cd = 7) AS dementia_4,
    (SELECT count(*) FROM jiritu WHERE jiritu_kbn = 36 AND jiritu_cd = 8) AS dementia_m
