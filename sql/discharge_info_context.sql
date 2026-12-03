-- 退所日以前で最も新しい家族行から、現在のキーパーソンと一致する人物の同居を確認する。
-- 家族行の値は表の列定義だけを参照し、行の内容は開発者へ出力しない。
SELECT family.kazoku_name,
       family.kazoku_age,
       relationship.zokugara_nm AS relationship_name,
       family.dokyo_kbn,
       family.make_ymd
FROM ktbl_ptprofile profile
LEFT JOIN LATERAL (
    SELECT k.kazoku_name, k.kazoku_age, k.zokugara_cd, k.dokyo_kbn, k.make_ymd
    FROM ktbl_r4_needs_kazoku k
    JOIN tbl_kikan_m facility ON facility.kikan_cd = k.kikan_cd
    WHERE k.ptid = profile.ptid
      AND k.kazoku_name = profile.kg1_name
      AND k.make_ymd <= :as_of_date
    ORDER BY k.make_ymd DESC, k.needs_seq DESC, k.rireki_id DESC
    LIMIT 1
) family ON TRUE
LEFT JOIN ktbl_zokugara_m relationship ON relationship.zokugara_id = family.zokugara_cd
WHERE profile.ptid = :ptid;
