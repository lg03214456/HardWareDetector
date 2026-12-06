# 移除溫度工具（LibreHardwareMonitor、PawnIO）以及它們留下的所有設定
# 會先列出找到的項目，你按 Y 確認後才會刪除

# 不是系統管理員的話，自動以系統管理員身分重新執行
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Start-Process powershell -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    exit
}
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'

function Find-Leftovers {
    $items = @()

    if (Get-Process LibreHardwareMonitor) {
        $items += [pscustomobject]@{ Kind = '正在執行的程式'; Name = 'LibreHardwareMonitor';
            Remove = { Stop-Process -Name LibreHardwareMonitor -Force } }
    }

    $wg = (winget list --id LibreHardwareMonitor.LibreHardwareMonitor -e --accept-source-agreements | Out-String)
    if ($wg -match 'LibreHardwareMonitor') {
        $items += [pscustomobject]@{ Kind = '已安裝的程式'; Name = 'LibreHardwareMonitor（winget）';
            Remove = { winget uninstall --id LibreHardwareMonitor.LibreHardwareMonitor -e --accept-source-agreements } }
    }

    foreach ($t in (Get-ScheduledTask | Where-Object TaskName -match 'Libre')) {
        $n = $t.TaskName; $p = $t.TaskPath
        $items += [pscustomobject]@{ Kind = '開機自動啟動排程'; Name = $n;
            Remove = { Unregister-ScheduledTask -TaskName $n -TaskPath $p -Confirm:$false }.GetNewClosure() }
    }

    foreach ($r in (Get-NetFirewallRule | Where-Object { $_.DisplayName -match 'Libre|8085' })) {
        $id = $r.Name
        $items += [pscustomobject]@{ Kind = '防火牆規則'; Name = "$($r.DisplayName)（$($r.Action)）";
            Remove = { Remove-NetFirewallRule -Name $id }.GetNewClosure() }
    }

    foreach ($m in ([regex]::Matches((netsh http show urlacl | Out-String), 'https?://\S+:8085/\S*'))) {
        $u = $m.Value
        $items += [pscustomobject]@{ Kind = '網址保留（網頁伺服器）'; Name = $u;
            Remove = { netsh http delete urlacl url=$u | Out-Null }.GetNewClosure() }
    }

    $keys = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
            'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
    foreach ($k in (Get-ItemProperty $keys | Where-Object { $_.DisplayName -match 'PawnIO' -and $_.UninstallString })) {
        $cmd = $k.UninstallString
        $items += [pscustomobject]@{ Kind = '驅動程式'; Name = "$($k.DisplayName)（會開啟它自己的解除安裝程式）";
            Remove = { Start-Process cmd.exe -ArgumentList "/c `"$cmd`"" -Wait }.GetNewClosure() }
    }
    return ,$items
}

function Show-Items($items) {
    if ($items.Count -eq 0) { Write-Host '  （沒有找到任何項目）' -ForegroundColor Green; return }
    $i = 1
    foreach ($it in $items) { Write-Host ("  {0}. [{1}] {2}" -f $i, $it.Kind, $it.Name); $i++ }
}

Write-Host ''
Write-Host '=== 移除溫度工具（LibreHardwareMonitor、PawnIO）===' -ForegroundColor Cyan
Write-Host '正在檢查電腦上的相關項目……'
$found = Find-Leftovers
Write-Host ''
Write-Host '找到以下項目：'
Show-Items $found

if ($found.Count -gt 0) {
    Write-Host ''
    $ans = Read-Host '要全部移除嗎？輸入 Y 確認，其他鍵取消'
    if ($ans -match '^[Yy]$') {
        foreach ($it in $found) {
            Write-Host "移除中：[$($it.Kind)] $($it.Name)"
            try { & $it.Remove } catch { Write-Host "  失敗：$($_.Exception.Message)" -ForegroundColor Yellow }
        }
        Start-Sleep -Seconds 2
        Write-Host ''
        Write-Host '=== 移除後再檢查一次 ===' -ForegroundColor Cyan
        $left = Find-Leftovers
        Show-Items $left
        $driver = Get-CimInstance Win32_SystemDriver | Where-Object Name -match 'pawn'
        Write-Host ''
        if ($driver) {
            Write-Host 'PawnIO 驅動程式還載入在系統裡，請「重新開機」後再執行一次這個工具確認。' -ForegroundColor Yellow
        }
        if ($left.Count -eq 0 -and -not $driver) {
            Write-Host '全部清乾淨了！小晶的其他功能不受影響，只是看不到溫度。' -ForegroundColor Green
        } elseif ($left.Count -gt 0) {
            Write-Host '還有項目沒清掉，可以把上面的畫面截圖給 Claude 看。' -ForegroundColor Yellow
        }
    } else {
        Write-Host '已取消，沒有刪除任何東西。'
    }
}
Write-Host ''
Read-Host '按 Enter 關閉'
