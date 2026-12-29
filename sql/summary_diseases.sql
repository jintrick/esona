-- ==============================================================================
-- 看護サマリー用 現病名・既往歴（利用者1名分・1病名1行）
-- ファイル名: summary_diseases.sql
--
-- 使い方: psql では  -v ptid=10000004  を渡す。読み取り専用（SELECTのみ）。
-- 従来の療養録シートと同じく、現病名は主病名を先頭に、既往歴は登録順に返す。
-- 抽出条件は sql/facesheet_complete.sql（検証済み）と同じ。
--
-- kind: 'current' = 現病名（コード管理） / 'past' = 既往歴（テキスト入力）
-- onset_date: 現病名の開始日。1910年以前は「発症日不詳」として扱う（従来シートの規則）。
-- onset_text: 既往歴の発症時期（「2019/03/09」「2020」「H21.6」など自由な書式の文字列）。
-- ==============================================================================

SELECT 'current'                                         AS kind,
       row_number() OVER (ORDER BY b.syubyou DESC, b.kaisi_ymd DESC) AS seq,
       (b.syubyou = 1)                                   AS is_main,
       COALESCE(NULLIF(b.direct_name, ''), m.byomei)     AS disease_name,
       b.kaisi_ymd                                       AS onset_date,
       NULL::text                                        AS onset_text,
       b.pt_seq                                          AS record_seq
FROM mtbl_byoreki b
LEFT JOIN mtbl_byomei_all m ON b.byomei_cd1 = m.byomei_cd
WHERE b.ptid = :ptid
  AND (b.del_flg = 0 OR b.del_flg IS NULL)
  AND (b.kaisi_ymd IS NULL OR b.kaisi_ymd <= COALESCE(:as_of_date, CURRENT_DATE))
  AND (b.tenki_ymd >= COALESCE(:as_of_date, CURRENT_DATE) OR b.tenki_ymd IS NULL)

UNION ALL

SELECT 'past', h.seq, false, h.byomei, NULL::date, NULLIF(h.hasho_ymd, ''), h.seq
FROM ktbl_ptbyoreki h
WHERE h.ptid = :ptid

ORDER BY kind, seq;
