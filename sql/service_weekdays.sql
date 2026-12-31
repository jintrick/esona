-- 自施設の居宅サービス（通所リハ・訪問リハなど、:service_codes の種類）の当月利用予定（利用者と ISO 曜日）。
-- 事業所番号は ktbl_riyorireki の通所・入所系サービス履歴から特定する。
-- 読み取り専用（SELECTのみ）。結果は保持せず、一覧を開くたびに読む。
SELECT DISTINCT
    plan.ptid,
    EXTRACT(ISODOW FROM plan.service_day)::integer AS weekday
FROM ktbl_riyo_head AS plan
WHERE plan.service_day >= CAST(:month_start AS date)
  AND plan.service_day < CAST(:next_month_start AS date)
  AND EXTRACT(ISODOW FROM plan.service_day) BETWEEN 1 AND 6
  AND plan.syurui_cd = ANY(:service_codes)
  AND plan.del_flg = 0
  AND plan.do_jigyosyo_no IN (
      SELECT history.jigyosyo_no
      FROM ktbl_riyorireki AS history
      WHERE history.syurui_cd IN ('16', '66', '52', '22', '25')
      GROUP BY history.jigyosyo_no
  );
