-- Accessの利用者番号をi-MEDIC内部のptidへ解決する。先頭ゼロの違いを吸収する。
WITH requested AS (
    SELECT DISTINCT unnest(:access_ids::bigint[]) AS access_id
),
resolved AS (
    SELECT DISTINCT
        COALESCE(NULLIF(ltrim(pt_num, '0'), ''), '0') AS normalized_pt_num,
        ptid
    FROM tbl_ptcnv
    WHERE pt_num ~ '^[0-9]+$'
)
SELECT requested.access_id, resolved.ptid
FROM requested
LEFT JOIN resolved
  ON resolved.normalized_pt_num = requested.access_id::text
ORDER BY requested.access_id, resolved.ptid;
