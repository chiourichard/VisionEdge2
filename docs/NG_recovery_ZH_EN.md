# 操作補充｜NG 處理與步驟順序

在「檢測流程設定」選「順序檢測」，開啟「流程與觸發設定」→「步驟預設值」→「NG 樣板命中時」。可點選個別檢查設定例外。儲存並套用後再試跑。舊配方保留原有判定，單張檢查仍獨立判定。

- 包裝站可選「等待修正，自動恢復」，並將「OK 樣板未符合」設成「等待符合」。畫面與分數持續更新，修正後仍須重新滿足 OK 確認條件。已完成且鎖定的步驟保留，最終複檢仍有效。
- 需要覆核時選「修正後人工確認」。NG 消失且辨識結果有效後，按「確認警報」或包裝面板的「已排除問題，繼續檢測」。系統重新檢查該步。
- 單件判退可選「立即判定 FAIL」。包裝循環須移除本件並確認清空後才可重新開始。
- 依序模式只判目前步驟的 NG。嚴格依序還會監看後續 OK 是否提前達標。自由順序會判斷所有尚未鎖定的步驟。
- 等待修正期間不送本輪結果。逾時、提前取走及結束條件仍有效。若需取走前持續複檢，請將包裝 ZLAN 回傳時機設為移除後結案。已送出的 PASS 無法撤回。

上線前以測試件確認正常完成、錯放後修正、提前取走和逾時。核對實際 PLC 每輪只收到預期結果。

# Operator supplement | NG handling and step order

For sequential inspection, open the workflow and trigger settings, then step defaults and the NG template action. Override individual steps as needed. Save, apply and test. Existing recipes keep their previous behavior. Single images are judged independently.

- For packing, choose automatic recovery and wait for OK on a missing match. Video and scores stay live. After correction, OK must qualify again. Locked steps are retained and final checks still apply.
- For manual review, clear the NG condition and wait for valid evidence. Confirm on the inspection or packing panel to recheck the step.
- Immediate FAIL ends the cycle. In packing mode remove the rejected item and wait for a clear station.
- Ordered inspection checks NG only on the current step. Strict order also monitors premature OK matches. Any order checks all unlocked steps.
- No result is sent while correcting. Timeouts and early removal still apply. To keep checking until removal, send the packing result at removal. An earlier PASS cannot be withdrawn.

Before production, test normal completion, correction, early removal and timeout. Check the actual PLC receives the expected result once per cycle.
