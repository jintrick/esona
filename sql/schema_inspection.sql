-- =============================================================================
-- i-MEDIC PostgreSQL 13.23 読み取り専用スキーマ・データ実態調査SQL
-- ファイル名: schema_inspection(2).sql
-- 目的: 匿名化設計確定のための事実調査（制約・依存・Category G実態・孤児ID）
-- 制限: すべてSELECT文のみで構成。外部拡張（pgcrypto等）非依存。実データ外部送信なし。
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 第1部: 物理制約とスキーマ構造の事実調査（机上推測の排除）
-- -----------------------------------------------------------------------------

-- 1-1. 物理的な外部キー（FOREIGN KEY）制約が実際に存在するか？
-- ※子テーブルと親テーブルの間にDBレベルのFK制約があるか、それともアプリ制御かを確定
SELECT 
    tc.table_name AS child_table,
    kcu.column_name AS child_column,
    ccu.table_name AS parent_table,
    ccu.column_name AS parent_column,
    rc.update_rule,
    rc.delete_rule,
    tc.constraint_name
FROM information_schema.table_constraints tc
JOIN information_schema.key_column_usage kcu 
    ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
JOIN information_schema.referential_constraints rc 
    ON tc.constraint_name = rc.constraint_name AND tc.table_schema = rc.constraint_schema
JOIN information_schema.constraint_column_usage ccu 
    ON ccu.constraint_name = tc.constraint_name AND ccu.table_schema = tc.table_schema
WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = 'public'
ORDER BY tc.table_name, kcu.column_name;

-- 1-2. 主キー（PRIMARY KEY）および UNIQUE 制約の定義一覧
SELECT 
    tc.table_name,
    tc.constraint_type,
    tc.constraint_name,
    kcu.column_name,
    kcu.ordinal_position
FROM information_schema.table_constraints tc
JOIN information_schema.key_column_usage kcu 
    ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
WHERE tc.constraint_type IN ('PRIMARY KEY', 'UNIQUE') 
  AND tc.table_schema = 'public'
  AND tc.table_name IN ('tbl_ptinf', 'tbl_user_m', 'tbl_bed_m', 'tbl_bedj', 'mtbl_ptinf_sub', 'ktbl_ptbyoreki', 'btbl_jnyutai')
ORDER BY tc.table_name, tc.constraint_type, kcu.ordinal_position;

-- 1-3. テーブルに付加されたトリガー（TRIGGER）の一覧
-- ※UPDATE時に自動発火するトリガー（監査ログ・タイムスタンプ自動更新等）の有無
SELECT 
    event_object_table AS target_table,
    trigger_name,
    action_timing,
    event_manipulation,
    action_statement
FROM information_schema.triggers
WHERE trigger_schema = 'public'
ORDER BY event_object_table, trigger_name;


-- -----------------------------------------------------------------------------
-- 第2部: ptid（患者ID）の分布・親欠損（孤児レコード）の実態調査
-- -----------------------------------------------------------------------------

-- 2-1. 親テーブル tbl_ptinf のID範囲とレコード件数
SELECT 
    count(*) AS total_rows,
    min(ptid) AS min_ptid,
    max(ptid) AS max_ptid,
    count(DISTINCT ptid) AS unique_ptids
FROM tbl_ptinf;

-- 2-2. 主要子テーブルにおける「親テーブル tbl_ptinf に存在しない孤児ptid」の実件数
-- ※FK制約の有無に関わらず、論理的に親不在のレコードが何件あるかを把握
SELECT 'tbl_bedj' AS table_name, count(DISTINCT b.ptid) AS orphan_ptid_count, count(*) AS orphan_rows
FROM tbl_bedj b
LEFT JOIN tbl_ptinf p ON b.ptid = p.ptid
WHERE b.ptid IS NOT NULL AND p.ptid IS NULL
UNION ALL
SELECT 'btbl_jnyutai', count(DISTINCT b.ptid), count(*)
FROM btbl_jnyutai b
LEFT JOIN tbl_ptinf p ON b.ptid = p.ptid
WHERE b.ptid IS NOT NULL AND p.ptid IS NULL
UNION ALL
SELECT 'ktbl_ptbyoreki', count(DISTINCT b.ptid), count(*)
FROM ktbl_ptbyoreki b
LEFT JOIN tbl_ptinf p ON b.ptid = p.ptid
WHERE b.ptid IS NOT NULL AND p.ptid IS NULL
UNION ALL
SELECT 'tbl_ptinf_gazo', count(DISTINCT b.ptid), count(*)
FROM tbl_ptinf_gazo b
LEFT JOIN tbl_ptinf p ON b.ptid = p.ptid
WHERE b.ptid IS NOT NULL AND p.ptid IS NULL
UNION ALL
SELECT 'tbl_ptacp', count(DISTINCT b.ptid), count(*)
FROM tbl_ptacp b
LEFT JOIN tbl_ptinf p ON b.ptid = p.ptid
WHERE b.ptid IS NOT NULL AND p.ptid IS NULL;

-- 2-3. varchar型 ptid を持つ5テーブルの最大文字長と格納値パターン
SELECT 
    table_name,
    column_name,
    data_type,
    character_maximum_length
FROM information_schema.columns
WHERE table_schema = 'public'
  AND lower(column_name) = 'ptid'
  AND data_type = 'character varying';


-- -----------------------------------------------------------------------------
-- 第3部: ベッド利用実績（tbl_bedj）のベースライン整合性調査
-- -----------------------------------------------------------------------------

-- 3-1. 元データにおける同一ベッド同日利用（重複）の有無
-- ※本番元データにおいてダブルブッキングが0件であることを確認
SELECT byoutou_id, room_id, bed_id, bed_ymd, count(DISTINCT ptid) AS concurrent_pt_count
FROM tbl_bedj
WHERE io_kbn = '1'
GROUP BY byoutou_id, room_id, bed_id, bed_ymd
HAVING count(DISTINCT ptid) > 1;

-- 3-2. 月別延べベッド稼働日数のベースライン集計（シフト後検証用）
SELECT 
    to_char(bed_ymd, 'YYYY-MM') AS yyyy_mm,
    count(*) AS total_bed_days,
    count(DISTINCT ptid) AS unique_active_pts
FROM tbl_bedj
WHERE io_kbn = '1'
GROUP BY to_char(bed_ymd, 'YYYY-MM')
ORDER BY yyyy_mm DESC
LIMIT 12;


-- -----------------------------------------------------------------------------
-- 第4部: Category G（未確定40,104列）のローカル実態プロファイリング
-- ※実データを外部送信せず、件数・最大文字長・カーディナリティのみ抽出
-- -----------------------------------------------------------------------------

-- 4-1. 帳票印刷ワークテーブル（tbl_print_temp* 等）のレコード保持数
-- ※実データが存在するか、TRUNCATE可能かを判定
SELECT 'tbl_print_temp1000' AS table_name, count(*) AS row_count FROM tbl_print_temp1000
UNION ALL
SELECT 'tbl_print_temp_th1000', count(*) FROM tbl_print_temp_th1000
UNION ALL
SELECT 'mtbl_print_temp2', count(*) FROM mtbl_print_temp2
UNION ALL
SELECT 'tbl_print_temp512', count(*) FROM tbl_print_temp512;

-- 4-2. mtbl_ptinf_sub の予備カラム（yobi_comm*）の利用状況と文字長
SELECT 
    count(*) AS total_count,
    count(NULLIF(yobi_comm1, '')) AS yobi_comm1_used,
    max(length(yobi_comm1)) AS yobi_comm1_maxlen,
    count(NULLIF(yobi_comm2, '')) AS yobi_comm2_used,
    max(length(yobi_comm2)) AS yobi_comm2_maxlen,
    count(NULLIF(yobi_comm3, '')) AS yobi_comm3_used,
    max(length(yobi_comm3)) AS yobi_comm3_maxlen
FROM mtbl_ptinf_sub;

-- 4-3. tbl_ptinf のメモ列（pt_memo1〜5）の利用状況と文字長
SELECT 
    count(*) AS total_records,
    count(NULLIF(pt_memo1, '')) AS memo1_used,
    max(length(pt_memo1)) AS memo1_maxlen,
    count(NULLIF(pt_memo2, '')) AS memo2_used,
    max(length(pt_memo2)) AS memo2_maxlen,
    count(NULLIF(pt_memo3, '')) AS memo3_used,
    max(length(pt_memo3)) AS memo3_maxlen
FROM tbl_ptinf;

-- 4-4. tbl_ptinf_gazo の画像データ格納状況
SELECT 
    count(*) AS total_records,
    count(gazo) AS non_null_gazo_count,
    max(octet_length(gazo)) AS max_image_bytes
FROM tbl_ptinf_gazo;

-- 4-5. tbl_ptacp（患者ACP記載・意向）のtext列の入力状況
SELECT 
    count(*) AS total_records,
    count(c_ahn_kisai) AS ahn_kisai_count,
    max(length(c_ahn_kisai)) AS ahn_kisai_maxlen,
    count(acp_kisai) AS acp_kisai_count,
    max(length(acp_kisai)) AS acp_kisai_maxlen
FROM tbl_ptacp;
