SELECT CASE WHEN COUNT(DISTINCT NULLIF(BTRIM(pt_num), '')) = 1
            THEN MIN(NULLIF(BTRIM(pt_num), '')) END AS resident_number
FROM tbl_ptcnv
WHERE ptid = :ptid;
