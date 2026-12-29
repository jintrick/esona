-- 利用者1名分の家族・連絡先（i-MEDIC の利用者プロファイルの介護者1〜3）。読み取り専用（SELECTのみ）。
-- 履歴を持たない表で、値は現在のもの。氏名の無い枠は返さない。
-- 複数の枠に主介護者の印が付くことがあるため、枠ごとに返す。
SELECT
    contact.position,
    contact.zip,
    contact.note,
    contact.name,
    relationship.zokugara_nm AS relationship,
    contact.is_primary_caregiver,
    contact.tel1,
    contact.tel2,
    contact.tel3,
    contact.address1,
    contact.address2
FROM ktbl_ptprofile p
CROSS JOIN LATERAL (VALUES
    (1, p.kg1_zip, p.kg1_bikou, p.kg1_name, p.kg1_zoku, p.kg1_flg::text = '1', p.kg1_tel1, p.kg1_tel2, p.kg1_tel3, p.kg1_adrs1, p.kg1_adrs2),
    (2, p.kg2_zip, p.kg2_bikou, p.kg2_name, p.kg2_zoku, p.kg2_flg::text = '1', p.kg2_tel1, p.kg2_tel2, p.kg2_tel3, p.kg2_adrs1, p.kg2_adrs2),
    (3, p.kg3_zip, p.kg3_bikou, p.kg3_name, p.kg3_zoku, p.kg3_flg::text = '1', p.kg3_tel1, p.kg3_tel2, p.kg3_tel3, p.kg3_adrs1, p.kg3_adrs2)
) AS contact(position, zip, note, name, relationship_code, is_primary_caregiver, tel1, tel2, tel3, address1, address2)
LEFT JOIN ktbl_zokugara_m relationship ON relationship.zokugara_id = contact.relationship_code
WHERE p.ptid = :ptid
  AND BTRIM(contact.name) <> ''
ORDER BY contact.position;
