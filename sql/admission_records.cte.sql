-- 入所・SS の有効・取消済み利用履歴と、入所日当日の居室。
WITH admission_records AS (
    SELECT
        r.ptid,
        r.rireki_id,
        r.date_s,
        r.time_s,
        (r.del_flg = 1) AS is_cancelled,
        CASE
            WHEN r.syurui_cd IN ('22', '25') THEN 'S'
            WHEN EXISTS (
                SELECT 1
                FROM ktbl_riyorireki previous
                WHERE previous.ptid = r.ptid
                  AND previous.date_s < r.date_s
                  AND previous.syurui_cd IN ('52', '22', '25')
                  AND previous.del_flg = 0
            ) THEN '再'
            ELSE '新'
        END AS admission_category,
        room.room_name,
        CASE WHEN r.syurui_cd IN ('22', '25') AND r.date_e < DATE '3000-01-01' THEN r.date_e END AS discharge_date,
        CASE WHEN r.syurui_cd IN ('22', '25') AND r.date_e < DATE '3000-01-01' THEN r.time_e END AS discharge_time,
        r.before_kbn,
        NULLIF(BTRIM(to_jsonb(r)->>'before_kkn_name'), '') AS before_kkn_name
    FROM ktbl_riyorireki r
    LEFT JOIN LATERAL (
        SELECT NULLIF(BTRIM(rm.room_name), '') AS room_name
        FROM tbl_inout io
        JOIN tbl_bedj bed
          ON bed.ptid = io.ptid
         AND bed.ioid = io.ioid
         AND bed.ik_kbn = io.ik_kbn
         AND bed.kikan_cd = io.kikan_cd
         AND bed.io_seq = io.io_seq
         AND bed.rec_sts = '0'
         AND bed.ent_date <= r.date_s
         AND bed.out_date >= r.date_s
        JOIN tbl_room_m rm
          ON rm.byoutou_id = bed.byoutou_id
         AND bed.room_id = rm.room_id::text
         AND rm.st_ymd <= r.date_s
         AND rm.ed_ymd >= r.date_s
        WHERE io.ptid = r.ptid
          AND io.io_nyuin_ymd = r.date_s
          AND io.io_kbn = '0'
          AND io.rec_sts = '0'
        ORDER BY bed.ent_date DESC, bed.bed_ymd DESC, bed.io_seq DESC, bed.ioid DESC, rm.st_ymd DESC
        LIMIT 1
    ) room ON TRUE
    WHERE r.syurui_cd IN ('52', '22', '25')
      AND r.del_flg IN (0, 1)
)
