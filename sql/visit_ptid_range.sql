-- 利用者番号体系の事前確認用。氏名などを返さず、件数と範囲だけを読む。
SELECT COUNT(ptid)::bigint AS ptid_count,
       MIN(ptid)::bigint AS min_ptid,
       MAX(ptid)::bigint AS max_ptid
FROM tbl_ptinf
WHERE ptid IS NOT NULL;
