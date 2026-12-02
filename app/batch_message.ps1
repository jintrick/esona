param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("missing_python", "finish")]
    [string]$Action,

    [Parameter(Mandatory = $true)]
    [ValidateSet("trial_start", "admission_import", "access_import")]
    [string]$Batch,

    [Parameter(Mandatory = $true)]
    [string]$LogPath,

    [int]$ExitCode = 0
)

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $utf8NoBom

$labels = @{
    "trial_start"      = "アプリの起動準備・起動 (trial_start)"
    "admission_import" = "入所記録の移行 (admission_import)"
    "access_import"    = "受診予定の取り込み (access_import)"
}
$failMessages = @{
    "trial_start"      = "アプリを起動できませんでした。記録ファイルを開発担当に渡してください。"
    "admission_import" = "移行を完了できませんでした。記録ファイルを開発担当に渡してください。"
    "access_import"    = "取り込みを完了できませんでした。記録ファイルを開発担当に渡してください。"
}

if ($Action -eq "missing_python") {
    $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $lines = @(
        "=== $stamp $($labels[$Batch]) ==="
        "[エラー] Python 3.12 が見つかりません。"
        "失敗段階: Python 3.12 の確認"
        "エラー種別: PythonNotFound"
        "エラー詳細: py -3.12 コマンドが見つかりません。Python 3.12 の導入状態を確認してください。"
    )
    $prefix = ""
    if ((Test-Path -LiteralPath $LogPath) -and ((Get-Item -LiteralPath $LogPath).Length -gt 0)) {
        $prefix = [Environment]::NewLine
    }
    $text = $prefix + ($lines -join [Environment]::NewLine) + [Environment]::NewLine
    [System.IO.File]::AppendAllText($LogPath, $text, $utf8NoBom)
    [Console]::WriteLine("[エラー] Python 3.12 が見つかりません。記録ファイルを開発担当に渡してください。")
    [Console]::WriteLine("")
    [Console]::WriteLine("記録ファイル: $LogPath")
    exit 0
}

if ($ExitCode -ne 0) {
    [Console]::WriteLine("")
    [Console]::WriteLine("[エラー] $($failMessages[$Batch])")
}
[Console]::WriteLine("")
[Console]::WriteLine("記録ファイル: $LogPath")
