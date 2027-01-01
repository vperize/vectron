# Runs the real setup script on Windows, with a stand-in for Claude Code. For GitHub's machines only, because it
# writes to the Startup folder and sets a variable of the signed-in user.
if (-not $env:GITHUB_ACTIONS) { Write-Host 'This is only for GitHub.'; exit 1 }
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$env:LOCALAPPDATA = Join-Path $env:RUNNER_TEMP 'local folder'  # with a space, like many user names
$folder = Join-Path $env:LOCALAPPDATA 'VectorClaude'
$config = Join-Path $folder 'bridge_config.json'
$tools = Join-Path $env:RUNNER_TEMP 'tools'
$notes = Join-Path $env:RUNNER_TEMP 'notes'
$shortcut = Join-Path ([Environment]::GetFolderPath('Startup')) 'Vector Claude connector.lnk'
New-Item -ItemType Directory -Force -Path $env:LOCALAPPDATA, $tools, $notes | Out-Null
[Environment]::SetEnvironmentVariable('ANTHROPIC_API_KEY', 'not-a-real-key', 'User')

Add-Type -OutputType ConsoleApplication -OutputAssembly (Join-Path $tools 'claude.exe') -TypeDefinition @'
using System;
class Claude {
    static void Main() {
        Console.In.ReadLine();
        Console.WriteLine("{\"type\":\"stream_event\",\"event\":{\"delta\":{\"type\":\"text_delta\",\"text\":\"Hello from the stand-in.\"}}}");
        Console.WriteLine("{\"type\":\"stream_event\",\"event\":{\"delta\":{\"stop_reason\":\"end_turn\"}}}");
    }
}
'@
$env:PATH = "$tools;$env:PATH"

function Setup {
    # In a PowerShell of its own, as a person would start it
    $out = & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'setup_vector_bridge.ps1') @args | Out-String
    $script:code = $LASTEXITCODE
    Write-Host "--- setup $args -> $code`n$out"
    return $out
}
function Check($What, $Right) {
    if (-not $Right) {
        $log = Join-Path $folder 'bridge.log'
        if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log | Write-Host }
        Write-Host "FAILED: $What"; exit 1
    }
    Write-Host "ok: $What"
}
function Running { @(Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe'" | Where-Object { $_.CommandLine -like '*vector_claude_bridge.py*' }) }
function Saved { Get-Content -LiteralPath $config -Raw | ConvertFrom-Json }

$env:GITHUB_ACTIONS = ''  # as for a person, whose window shouldn't have the rights that this one has
$out = Setup
$env:GITHUB_ACTIONS = 'true'
Check 'it refuses administrator rights' ($code -eq 1 -and $out -match 'administrator rights' -and -not (Test-Path -LiteralPath $folder))

$out = Setup -Extras on -Skills 'work,sight,cube,research,alerts,briefing,battery' -Body on -Return on -Town 'Leeds, UK'
Check 'it installs and answers' ($code -eq 0 -and $out -match 'Hello from the stand-in')
Check 'it knows the town' ((Saved).BRIDGE_TOWN -eq 'Leeds, UK')
Check 'it keeps a record of his battery' (Test-Path -LiteralPath (Join-Path $folder 'battery.log'))
Check 'it starts at sign-in' (Test-Path -LiteralPath $shortcut)
$key = (Saved).BRIDGE_KEY

$out = Setup -Extras off
Check 'extras stay on while skills need them' ($code -eq 1 -and (Saved).BRIDGE_EXTRAS -eq 'on' -and (Running))

$out = Setup -Learn off -Topics 'migraine, (naps OR sleep) AND \"primary care\"'
Check 'the topics keep their quotes' ((Saved).BRIDGE_TOPICS -eq 'migraine, (naps OR sleep) AND "primary care"')
Check 'an update keeps the key and the skills' ($code -eq 0 -and (Saved).BRIDGE_KEY -eq $key -and (Saved).BRIDGE_SKILLS -match 'cube' -and (Saved).BRIDGE_LEARN -eq 'off')

$python = Join-Path $folder 'venv\Scripts\python.exe'
Remove-Item -LiteralPath (Join-Path $folder 'venv\Lib\site-packages\pip') -Recurse -Force
$out = Setup
Check 'a damaged private Python is made again' ($code -eq 0)

# The bar on the screen: it stays while its input is open, and goes when that closes
$start = New-Object Diagnostics.ProcessStartInfo $python, "`"$(Join-Path $folder 'vector_bar.py')`""
$start.UseShellExecute = $false; $start.RedirectStandardInput = $true
$bar = [Diagnostics.Process]::Start($start)
$early = $bar.WaitForExit(4000)
$bar.StandardInput.Close()
Check 'the bar shows, and goes again' (-not $early -and $bar.WaitForExit(10000) -and $bar.ExitCode -eq 0)

& $python (Join-Path $folder 'vector_work.py') notes $notes
Check 'the settings command in the readme works' ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath (Join-Path $folder 'work.json')))

# What a job on the person's own folder leaves, and what he knows about them
$job = Join-Path $folder 'jobs\2026-01-01-000000'
New-Item -ItemType Directory -Force -Path (Join-Path $job 'copy\sub'), (Join-Path $folder 'before\x') | Out-Null
Set-Content -LiteralPath (Join-Path $job 'job.json') '{"folder": "cohort", "approval": "waiting", "files": ["sub\\a.py"]}'
Set-Content -LiteralPath (Join-Path $job 'report.md') 'report'
Set-Content -LiteralPath (Join-Path $job 'copy\sub\a.py') 'x = 1'
Set-Content -LiteralPath (Join-Path $folder 'before\x\a.py') 'x = 0'
Set-Content -LiteralPath (Join-Path $notes 'Notes.md') 'note'
foreach ($name in 'about_me.md', 'about_me.old.md', 'memory.json', 'sight.json') { Set-Content -LiteralPath (Join-Path $folder $name) '{' }
Set-Content -LiteralPath $config '{"BRIDGE_KEY": "cut o'
Set-Content -LiteralPath (Join-Path $folder 'volume.json') '{"volume": 4}'

$out = Setup
Check 'damaged settings are not written over' ($code -eq 1 -and $out -match 'damaged')
$out = Setup -Remove
Check 'it removes itself, also with damaged settings' ($code -eq 0 -and -not (Running) -and -not (Test-Path -LiteralPath $shortcut))
Check 'it says that he may be muted' ($out -match 'His volume was Medium High')
$left = @(Get-ChildItem -LiteralPath $folder -Recurse -File | ForEach-Object { $_.FullName.Substring($folder.Length + 1) } | Sort-Object)
Check "only the person's own work is left: $left" ("$left" -eq 'before\x\a.py finished\2026-01-01-000000\copy\sub\a.py finished\2026-01-01-000000\report.md')
Check 'the notes are still there' (Test-Path -LiteralPath (Join-Path $notes 'Notes.md'))
Write-Host 'All good.'
