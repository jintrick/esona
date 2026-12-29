-- ==============================================================================
-- 体重推移表の一覧用の取り込み（利用者ごとに1行）
-- ファイル名: weight_list.sql
--
-- 体重    : tbl_result の 900000008 のうち、削除されていない行（del_flg = 1 を除く）。
--           測定日の新しい順、同じ日は測定時刻・seq の新しい方。先頭が最新、2件目が前回。
--           数値でない値と、:weight_min〜:weight_max の外の値は除く。
-- 身長    : 栄養アセスメント（etbl3_eiyo_ass_d）の最新。その測定日より後のバイタル入力（900000007）があれば、それを使う。
--           栄養アセスメントの身長が範囲外で、より新しいバイタル入力も無ければ空にする。
--           身長の測定日（height_date）は、採用した記録の日付（バイタル入力の測定日、または栄養アセスメントの測定日）。身長を空にするときは測定日も空にする。
-- 栄養アセスメントの体重は使わない（施設管理からの転記。docs/summary_field_mapping.md 15章）。
-- 読み取り専用（SELECT のみ）。結果は保持せず、開くたびに読む。
-- ==============================================================================
WITH p AS (
    SELECT unnest(CAST(:ptids AS numeric[])) AS ptid
),
kikan AS (
    SELECT kikan_cd FROM tbl_kikan_m
)
SELECT
    p.ptid,
    w_latest.weight_kg,
    w_latest.measured_on AS weight_date,
    w_previous.weight_kg AS previous_weight,
    COALESCE(
        v_height.height_vital,
        CASE WHEN assessed.height BETWEEN :height_min AND :height_max THEN assessed.height END
    ) AS height,
    CASE
        WHEN v_height.height_vital IS NOT NULL THEN v_height.height_vital_date
        WHEN assessed.height BETWEEN :height_min AND :height_max THEN assessed.jishi_date
    END AS height_date
FROM p
LEFT JOIN LATERAL (
    SELECT r.result::numeric AS weight_kg, r.jissiymd AS measured_on
    FROM tbl_result r
    WHERE r.ptid = p.ptid
      AND r.kensaid::text = '900000008'
      AND r.del_flg IS DISTINCT FROM 1
      AND r.jissiymd IS NOT NULL
      AND CASE WHEN r.result ~ '^[0-9]+(\.[0-9]+)?$' THEN r.result::numeric BETWEEN :weight_min AND :weight_max ELSE false END
    ORDER BY r.jissiymd DESC, r.jissitime DESC NULLS LAST, r.seq DESC
    LIMIT 1
) w_latest ON true
LEFT JOIN LATERAL (
    SELECT r.result::numeric AS weight_kg
    FROM tbl_result r
    WHERE r.ptid = p.ptid
      AND r.kensaid::text = '900000008'
      AND r.del_flg IS DISTINCT FROM 1
      AND r.jissiymd IS NOT NULL
      AND CASE WHEN r.result ~ '^[0-9]+(\.[0-9]+)?$' THEN r.result::numeric BETWEEN :weight_min AND :weight_max ELSE false END
    ORDER BY r.jissiymd DESC, r.jissitime DESC NULLS LAST, r.seq DESC
    LIMIT 1 OFFSET 1
) w_previous ON true
LEFT JOIN LATERAL (
    SELECT b.height, b.jishi_date
    FROM etbl3_eiyo_ass_d b
    JOIN kikan ON kikan.kikan_cd = b.kikan_cd
    WHERE b.ptid = p.ptid
      AND b.height > 0
    ORDER BY b.jishi_date DESC NULLS LAST, b.cre_date DESC, b.rireki_id DESC
    LIMIT 1
) assessed ON true
LEFT JOIN LATERAL (
    SELECT r.result::numeric AS height_vital, r.jissiymd AS height_vital_date
    FROM tbl_result r
    WHERE r.ptid = p.ptid
      AND r.kensaid::text = '900000007'
      AND r.del_flg IS DISTINCT FROM 1
      AND r.jissiymd > COALESCE(assessed.jishi_date, DATE '1900-01-01')
      AND CASE WHEN r.result ~ '^[0-9]+(\.[0-9]+)?$' THEN r.result::numeric BETWEEN :height_min AND :height_max ELSE false END
    ORDER BY r.jissiymd DESC, r.seq DESC
    LIMIT 1
) v_height ON true;
