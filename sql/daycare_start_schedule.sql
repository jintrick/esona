-- 通所連絡票（開始）の、利用開始日から4週間以内の利用曜日と入浴介助加算（要介護）を i-MEDIC から読む。
-- :ptids と :start_dates は同じ長さの配列で、同じ位置どうしが1組になる。
WITH requested AS (
    SELECT DISTINCT ptid, start_date
    FROM unnest(CAST(:ptids AS bigint[]), CAST(:start_dates AS date[])) AS req(ptid, start_date)
    WHERE start_date IS NOT NULL
),
facility_jigyosyo AS (
    SELECT history.jigyosyo_no
    FROM ktbl_riyorireki AS history
    WHERE history.syurui_cd IN ('16', '66', '52', '22', '25')
    GROUP BY history.jigyosyo_no
)
SELECT
    req.ptid,
    req.start_date,
    EXTRACT(ISODOW FROM h.service_day)::integer AS weekday,
    BOOL_OR(d.data_id IS NOT NULL) AS has_bathing
FROM requested req
JOIN ktbl_riyo_head h
  ON h.ptid = req.ptid
 AND h.syurui_cd IN ('16', '66')
 AND h.del_flg = 0
 AND h.service_cd NOT IN ('662112', '662122')
 AND h.service_day >= req.start_date
 AND h.service_day < (req.start_date + INTERVAL '28 days')::date
 AND EXTRACT(ISODOW FROM h.service_day)::integer BETWEEN 1 AND 6
 AND h.do_jigyosyo_no IN (SELECT jigyosyo_no FROM facility_jigyosyo)
LEFT JOIN ktbl_riyo_data d
  ON d.kikan_cd = h.kikan_cd
 AND d.data_id = h.data_id
 AND d.ptid = h.ptid
 AND d.service_day = h.service_day
 AND d.del_flg = 0
 AND d.service_cd IN ('165301', '165302', '165303')
GROUP BY req.ptid, req.start_date, EXTRACT(ISODOW FROM h.service_day)::integer
ORDER BY req.ptid, req.start_date, weekday;
