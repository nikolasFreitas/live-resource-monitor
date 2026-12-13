@echo off
rem Makes shortcuts to monitor.cmd in the Start menu, per user, without administrator rights.
rem Options: /desktop also makes a Desktop shortcut. /remove removes the shortcuts. /dir FOLDER uses FOLDER instead. /? shows the usage.
rem Exit codes: 0 done. 1 a shortcut could not be written or removed. 2 unknown or incomplete option. 3 Python 3.11 or newer was not found.
setlocal
set "NoDefaultCurrentDirectoryInExePath=1"
set "LRM_HOME=%~dp0"
set "LRM_ARGS=%*"
set "LRM_USAGE=Usage: install.cmd [/desktop] [/remove] [/dir FOLDER]"
if "%~1"=="/?" (echo(%LRM_USAGE%& exit /b 0)
set "LRM_PY=python"
where /q $PATH:py && set "LRM_PY=py -3"
call %LRM_PY% -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 || (echo Python 3.11 or newer was not found; nothing was created. & exit /b 3)
powershell -NoProfile -Command "$t=@([regex]::Matches([string]$env:LRM_ARGS,'\x22[^\x22]*\x22|\S+')|ForEach-Object{$_.Value.Trim([char]34)}); $dir=$null; $opt=@(); $bad=@(); for($i=0;$i -lt $t.Count;$i++){ if($t[$i] -ieq '/dir' -and $i+1 -lt $t.Count){$i++; $dir=$t[$i]} elseif($t[$i] -ieq '/desktop' -or $t[$i] -ieq '/remove'){$opt+=$t[$i].ToLower()} else {$bad+=$t[$i]} }; if($bad){Write-Host ('Unknown or incomplete option: '+($bad -join ' ')); Write-Host $env:LRM_USAGE; exit 2}; $rm=$opt -contains '/remove'; $name='Live Resource Monitor.lnk'; $p=@(); if($null -ne $dir){$p+=$dir} else {$p+=[Environment]::GetFolderPath('Programs'); if($rm -or $opt -contains '/desktop'){$p+=[Environment]::GetFolderPath('Desktop')}}; $h=$env:LRM_HOME; if($h.Length -gt 3){$h=$h.TrimEnd('\')}; $done=@(); $n=0; $verb='made'; if($rm){$verb='removed'}; foreach($d in $p){ $f=$null; try{ if($rm){ $f=Join-Path $d $name; if(Test-Path -LiteralPath $f){ Remove-Item -LiteralPath $f -ErrorAction Stop; Write-Host ('Removed '+$f); $done+=$f; $n++ } } else { $f=Join-Path $d $name; $w=New-Object -ComObject WScript.Shell; $s=$w.CreateShortcut($f); $s.TargetPath=(Join-Path $env:LRM_HOME 'monitor.cmd'); $s.WorkingDirectory=$h; $s.Description='Starts the Live Resource Monitor'; $s.Save(); Write-Host ('Created '+$s.FullName); $done+=$s.FullName; $n++ } } catch { $where='folder '+$d; if($f){$where=$f}; Write-Host ('Could not write or remove the shortcut in '+$where+': '+$_.Exception.Message); if($done){Write-Host ('Already '+$verb+' in this run: '+($done -join '; '))}; Write-Host 'Check that the folder path uses only characters of the Windows ANSI code page.'; exit 1 } }; if($rm -and -not $n){Write-Host 'No shortcut to remove.'}"
exit /b %errorlevel%
