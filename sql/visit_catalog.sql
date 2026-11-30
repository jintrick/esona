-- 外部医療機関と診療科の表示用候補。個人データは含めない。
SELECT hospital.skikan_name AS hospital_name,
       department.ssinryou_name AS specialty_name
FROM tbl_skikan_m hospital
LEFT JOIN tbl_ssinryouka_m department
  ON department.kikan_cd = hospital.kikan_cd
 AND department.skikan_cd = hospital.skikan_cd
WHERE NULLIF(BTRIM(hospital.skikan_name), '') IS NOT NULL
ORDER BY hospital.skikan_name, department.ssinryou_name;
