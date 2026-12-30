-- ==============================================================================
-- i-MEDIC 経過記録の CCr 記載候補（取り消されていない記録を新しい順）
-- ファイル名: patient_ccr_records.sql
--
-- tbl_keika_kiroku.subject から CCr / クレアチニンクリアランス の文字を含む行を返す。
-- btbl_keika_kiroku・ktbl_keikakiroku は別の表であり使用しない。
-- ==============================================================================
SELECT sid,
       kdt::date AS recorded_date,
       kti,
       subject
FROM tbl_keika_kiroku
WHERE ptid = :ptid
  AND torikesi_flg = 0
  AND subject IS NOT NULL
  AND (
      subject ~* '[cｃ][cｃ][rｒ]'
      OR subject LIKE '%クレアチニンクリアランス%'
      OR subject LIKE '%ｸﾚｱﾁﾆﾝｸﾘｱﾗﾝｽ%'
  )
ORDER BY kdt DESC, kti DESC, sid DESC;
