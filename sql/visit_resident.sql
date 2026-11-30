-- 受診予定で利用する利用者台帳と現在のフロア。i-MEDIC は読み取り専用。
WITH current_bed AS (
    SELECT ptid, byoutou_id,
           COALESCE(upymd, creymd) AS floor_record_date,
           ROW_NUMBER() OVER (
               PARTITION BY ptid
               ORDER BY ent_date DESC, ioid DESC, io_seq DESC
           ) AS rn
    FROM tbl_bedj
    WHERE rec_sts = '0'
      AND out_date >= DATE '3000-01-01'
      AND byoutou_id > 0
      AND bed_id <> ''
)
SELECT p.ptid, p.pt_name,
       COALESCE(p.upymd, p.creymd) AS identity_record_date,
       byo.byoutou_name,
       bed.floor_record_date
FROM tbl_ptinf p
LEFT JOIN current_bed bed ON bed.ptid = p.ptid AND bed.rn = 1
LEFT JOIN tbl_byoutou_m byo ON byo.byoutou_id = bed.byoutou_id
WHERE p.ptid = ANY(:ptids);
