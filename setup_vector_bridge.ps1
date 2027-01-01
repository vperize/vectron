# Sets up the Vector-to-Claude connector on Windows and starts it at every sign-in.
#
# Run it from PowerShell (no administrator rights needed):
#   powershell -ExecutionPolicy Bypass -File .\setup_vector_bridge.ps1
#
# It installs what is in the folder src next to it, so keep the whole download together. It
# is safe to run again:
# it keeps the existing password and replaces the running connector.
#
#   -Auth api      Claude Code uses the API key in ANTHROPIC_API_KEY. This is the default
#   -Auth plan     Claude Code uses the account you signed in to with it. Read "Which
#                  Claude account" in README.md first
#
# Add any of these to the end of the command above:
#   -Extras on     web search, weather, news, a memory and a character (off: turn off)
#   -Learn off     stops him learning about you from what you say (on: start again)
#   -Voice villain-metal  gives him a voice of his own: a calm, metallic villain. The other
#                  is sidekick, a quick, warm woman (off: his built-in voice). The first
#                  time, this downloads 350 MB
#   -Body on       lets Claude drive Vector and look around (off: turn off)
#   -Return on     after a question that took him off his charger, he drives back to it by himself.
#                  It needs -Body on (off: turn off)
#   -Sleep 22:00-07:00  has him on his charger and asleep then, every night, and mutes his snoring (off: turn off)
#   -Sounds on     gives him short remarks for when he is stroked or picked up. It needs
#                  a voice (off: turn off)
#   -Skills work   add-on skills, such as work,sight,cube (off: none). They need the extras.
#                  work   start Claude Code jobs, check on your site or game, take notes
#                  sight  he reads what you hold up, and finds things on a patrol
#                  cube   his cube as a remote control, and focus sessions
#                  research  finds and argues about papers, and says when an analysis
#                         has finished that you started with: vector-run <command>
#                  alerts  reminds you five minutes before each event in your calendar, and
#                         shows a thin red bar on the screen while a job or vector-run is busy
#                  briefing  his Threat Assessment, a report on your day, once each morning and
#                         when you say "status report"
#                  battery  keeps a record of his battery and of when he leaves his charger, to
#                         see later why he went quiet. It is battery.log in %LOCALAPPDATA%\VectorClaude
#   -Town 'Leeds, UK'  your town, for the weather in that report ('': the one he was asked to remember)
#   -Topics 'sleep apnoea, stroke'  what new papers it looks for, three at most ('': none). AND, OR,
#                      brackets and \"whole phrases\", with those backslashes, work too
#   -Bar off       no such bar (on: show it again)
#   -Calendar      asks for a private calendar link he may read (blank: stop reading it)
#   -Remove        removes the connector and everything he knows about you. It keeps your notes,
#                  what finished jobs made, changes still waiting for your click, and the
#                  versions of your files from before the changes you approved
param([switch]$Remove, [switch]$Calendar, [ValidateSet('api', 'plan')][string]$Auth,
    [ValidateSet('on', 'off')][string]$Extras, [ValidateSet('on', 'off')][string]$Learn,
    [ValidateSet('villain-metal', 'sidekick', 'off')][string]$Voice, [ValidateSet('on', 'off')][string]$Body,
    [ValidateSet('on', 'off')][string]$Return,
    [ValidateSet('on', 'off')][string]$Sounds, [ValidateSet('on', 'off')][string]$Bar, [ValidatePattern('^[a-z]+(,[a-z]+)*$')][string[]]$Skills,
    [string]$Town, [string]$Topics,
    [ValidatePattern('^(off|([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d)$')][string]$Sleep)

$ErrorActionPreference = 'Stop'
$Port = 8095
$Folder = Join-Path $env:LOCALAPPDATA 'VectorClaude'
$Bridge = Join-Path $Folder 'vector_claude_bridge.py'
$ConfigFile = Join-Path $Folder 'bridge_config.json'
$Modules = 'vector_extras.py', 'vector_learn.py', 'vector_voice.py', 'vector_body.py', 'vector_sleep.py', 'vector_snore.py', 'vector_sounds.py', 'vector_skills.py', 'vector_modes.py'
$Venv = Join-Path $Folder 'venv'

$StoppedBridge = $null  # what to start again if this ends early

function Stop-WithMessage($Message) {
    Write-Host ''
    Write-Host $Message -ForegroundColor Yellow
    if ($StoppedBridge) { Start-Bridge $StoppedBridge }
    exit 1
}

function Read-Config {
    if (-not (Test-Path -LiteralPath $ConfigFile)) { return $null }
    try { return Get-Content -LiteralPath $ConfigFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { return $null }
}

function Get-ShortcutPath {
    Join-Path ([Environment]::GetFolderPath('Startup')) 'Vector Claude connector.lnk'
}

function Stop-RunningBridge {
    # Let it finish what Vector is saying first. An answer that is cut off leaves him frozen.
    $key = (Read-Config).BRIDGE_KEY
    if ($key) {
        try {
            Invoke-RestMethod -Uri "http://127.0.0.1:$Port/stop" -Method Post -TimeoutSec 150 `
                -Headers @{ Authorization = "Bearer $key" } | Out-Null
            Start-Sleep -Seconds 1
        } catch {
            if ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 409) {
                Stop-WithMessage 'Vector is still busy with a job, a patrol or a focus session, and this would cut it off. Run this again when that is over.'
            }
        }  # otherwise it isn't running, or it is an older one
    }
    # Only processes that are running this exact copy of the connector.
    Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains($Bridge) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

function New-StartupShortcut($Pythonw) {
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut((Get-ShortcutPath))
    $shortcut.TargetPath = $Pythonw
    $shortcut.Arguments = '"' + $Bridge + '"'
    $shortcut.WorkingDirectory = $Folder
    $shortcut.Description = 'Lets Vector talk to Claude'
    $shortcut.Save()
}

function Start-Bridge($Pythonw) {
    Start-Process -FilePath $Pythonw -ArgumentList ('"' + $Bridge + '"') -WorkingDirectory $Folder
}

function Find-Claude {
    # Only the program itself. A .cmd file, which npm makes, loses part of what it is given.
    $default = Join-Path $HOME '.local\bin\claude.exe'
    if (Test-Path -LiteralPath $default) { return $default }
    $command = Get-Command claude -CommandType Application -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -like '*.exe' } | Select-Object -First 1
    if ($command) { return $command.Source }
    return $null
}

function Find-Pythonw {
    foreach ($name in 'py', 'python') {
        if (-not (Get-Command $name -CommandType Application -ErrorAction SilentlyContinue)) { continue }
        $found = & $name -c "import os, sys; print(os.path.join(os.path.dirname(sys.executable), 'pythonw.exe') if sys.version_info >= (3, 10) else '')"
        # Python from the Microsoft Store keeps what it writes to AppData in a private place, where nothing here would find it.
        if ($LASTEXITCODE -eq 0 -and $found -and $found -notlike '*\WindowsApps\*' -and (Test-Path -LiteralPath $found)) { return $found }
    }
    return $null
}

function New-Password {
    $bytes = New-Object byte[] 16
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    $random.GetBytes($bytes)
    return -join ($bytes | ForEach-Object { $_.ToString('x2') })
}

function Save-FinishedJobs {
    # Reports and drafts about your own folders are only here. The other jobs' work is among the notes already.
    foreach ($file in Get-ChildItem -Path (Join-Path $Folder 'jobs\*\job.json') -ErrorAction SilentlyContinue) {
        $from = Split-Path $file.FullName
        $to = Join-Path $Folder "finished\$(Split-Path $from -Leaf)"
        try { $job = Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 | ConvertFrom-Json } catch { continue }
        if ($job.folder -in '', 'notes') { continue }
        $names = @('report.md')
        if ($job.approval -eq 'waiting') { $names += @($job.files | ForEach-Object { "copy\$_" }) }
        foreach ($name in $names) {
            $source = Join-Path $from $name
            if (-not (Test-Path -LiteralPath $source)) { continue }
            $target = Join-Path $to $name
            New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null
            Copy-Item -LiteralPath $source -Destination $target -Force
        }
    }
}

if ($Remove) {
    Stop-RunningBridge
    $muted = Join-Path $Folder 'volume.json'
    if (Test-Path -LiteralPath $muted) {  # only there while he sleeps, and if he could not get his volume back just now
        try { $volume = [int](Get-Content -LiteralPath $muted -Raw | ConvertFrom-Json).volume } catch { $volume = 5 }
        Write-Host "Vector may still be muted from his sleep. His volume was $(('Low', 'Medium Low', 'Medium', 'Medium High', 'High')[$volume - 1]). Set it on WirePod's page, under Bot Settings > Volume." -ForegroundColor Yellow
    }
    # A window with a job to approve runs from this folder too, and would keep files in use.
    Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains("$Folder\") } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1
    Save-FinishedJobs
    $names = @('vector_*.py', 'wirepod-errors-*.log', '*.new' | ForEach-Object { Get-ChildItem -LiteralPath $Folder -Filter $_ -Name -ErrorAction SilentlyContinue }) + 'vector-run.exe', 'bridge.log', 'bridge.old.log', 'sleep.json', 'volume.json', 'sight.json', 'work.json', 'briefing.json', 'battery.log', 'jobs', 'research', 'memory.json', 'about_me.md', 'about_me.old.md', 'recent_chats.jsonl', 'voice', '__pycache__'
    # What he knows about you goes first, and one file that is in use doesn't keep the rest.
    $files = @($ConfigFile) + ($names | ForEach-Object { Join-Path $Folder $_ }) + @((Get-ShortcutPath), $Bridge, (Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\vector-run.exe'), $Venv)
    foreach ($file in $files) {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Recurse -Force -ErrorAction SilentlyContinue }
    }
    # What was being asked when it was cut off, with what he knows about you
    Get-ChildItem -LiteralPath $env:TEMP -Directory -Filter 'vector-claude-*' -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    $left = @($files | Where-Object { Test-Path -LiteralPath $_ })
    if ($left) { Stop-WithMessage "These could not be deleted, because a program is using them. Close it and run this again:`n$($left -join "`n")" }
    Write-Host 'The connector is stopped and removed. Claude Code, Python and WirePod are untouched.'
    $finished = Join-Path $Folder 'finished'
    if (Test-Path -LiteralPath $finished) { Write-Host "Reports of jobs in your own folders, and changes you had not saved yet, are in $finished" }
    $before = Join-Path $Folder 'before'
    if (Test-Path -LiteralPath $before) { Write-Host "Your own files from before the changes you approved are still in $before" }
    exit 0
}

# Started from here, the connector would have those rights too, and so would WirePod if it has to start it again. Where
# Windows doesn't ask before giving them (EnableLUA is 0), and on GitHub's machines, every window has them.
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$asks = (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System' -Name EnableLUA -ErrorAction SilentlyContinue).EnableLUA -ne 0
if ($admin -and $asks -and -not $env:GITHUB_ACTIONS) {
    Stop-WithMessage 'This window has administrator rights, which the connector must not have. Open PowerShell in the normal way and run this again.'
}

Write-Host '1 of 4: checking Python and Claude Code'
$Program = Join-Path $PSScriptRoot 'src'
if (-not (Test-Path -LiteralPath (Join-Path $Program 'vector_claude_bridge.py'))) {
    Stop-WithMessage "The folder src with the program is missing. Download the whole repository, then run this again from its folder. Looked in: $PSScriptRoot"
}
$pythonw = Find-Pythonw
if (-not $pythonw) {
    Stop-WithMessage 'Python 3.10 or later is missing (the one from the Microsoft Store does not work for this). Run: winget install -e --id Python.Python.3.13   Then open a NEW PowerShell window and run this again.'
}
$claude = Find-Claude
if (-not $claude) {
    Stop-WithMessage 'Claude Code is missing. Run: irm https://claude.ai/install.ps1 | iex   Then open a NEW PowerShell window and run this again.'
}
$saved = Read-Config
if (-not $saved -and (Test-Path -LiteralPath $ConfigFile)) {
    Stop-WithMessage "The settings in $ConfigFile are damaged. Correct that file, or delete it to start with new ones, and run this again."
}
if (-not $Auth) {
    # Versions from before this could be chosen always used the signed-in account.
    $Auth = if ($saved -and $saved.BRIDGE_AUTH) { $saved.BRIDGE_AUTH } elseif ($saved) { 'plan' } else { 'api' }
}
if ($Auth -eq 'plan') {
    & $claude auth status | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Stop-WithMessage "Claude Code is not signed in. Run: & `"$claude`" auth login   Then run this again."
    }
} else {
    $key = [Environment]::GetEnvironmentVariable('ANTHROPIC_API_KEY', 'User')
    if (-not $key) { $key = [Environment]::GetEnvironmentVariable('ANTHROPIC_API_KEY', 'Machine') }
    if ($key) { $env:ANTHROPIC_API_KEY = $key }  # this window may be older than the key
    else { Stop-WithMessage 'There is no API key. Make one at https://platform.claude.com, save it as the user environment variable ANTHROPIC_API_KEY (search Windows for "environment variables"), open a NEW PowerShell window and run this again. Or read "Which Claude account" in README.md.' }
}

Write-Host '2 of 4: installing the connector'
New-Item -ItemType Directory -Force -Path $Folder | Out-Null
$list = "$($Skills -join ',')"
$needed = @($Modules | ForEach-Object { Join-Path 'src' $_ }) + 'requirements.txt' + 'requirements-voice.txt' + @($list.Split(',') | Where-Object { $_ -and $_ -ne 'off' } | ForEach-Object { Join-Path 'src' "vector_$_.py" })
$found = @($needed | Where-Object { Test-Path -LiteralPath (Join-Path $PSScriptRoot $_) })
$wanted = ($Extras -eq 'on') -or ($Body -eq 'on') -or ($Sounds -eq 'on') -or $Skills -or ($Sleep -and $Sleep -ne 'off') -or ($Voice -and $Voice -ne 'off')
if (($wanted -or $found) -and $found.Count -lt $needed.Count) {
    Stop-WithMessage "These files are missing: $(@($needed | Where-Object { $_ -notin $found }) -join ', '). Download the whole repository, then run this again from its folder. Looked in: $PSScriptRoot"
}
$hasSkills = if ($Skills) { $list -ne 'off' } else { [bool]$saved.BRIDGE_SKILLS }
$hasExtras = if ($Extras) { $Extras -eq 'on' } else { $saved.BRIDGE_EXTRAS -eq 'on' }
if ($hasSkills -and -not $hasExtras) {
    Stop-WithMessage 'The skills need the extras. Add -Extras on, or switch the skills off too with -Skills off.'
}
# Before anything changes, because this ends here if he is busy.
Stop-RunningBridge
$running = Join-Path $Venv 'Scripts\pythonw.exe'
if ($saved -and (Test-Path -LiteralPath $Bridge)) { $StoppedBridge = if (Test-Path -LiteralPath $running) { $running } else { $pythonw } }
if ($found) {
    # These need a few packages. A private copy of Python's packages keeps them away
    # from everything else on this computer.
    $private = Join-Path $Venv 'Scripts\pythonw.exe'
    $python = Join-Path $Venv 'Scripts\python.exe'
    $works = $false
    if (Test-Path -LiteralPath $python) {  # not if its Python was removed, or making it was cut off
        try { & $python -c 'import pip'; $works = $LASTEXITCODE -eq 0 } catch { }
    }
    if (-not $works) {
        & (Join-Path (Split-Path $pythonw) 'python.exe') -m venv --clear $Venv
        if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'Python could not make its private folder for the extra packages. Run this again.' }
    }
    # Exact versions, each checked against the hash in the list.
    $lists = @('-r', (Join-Path $PSScriptRoot 'requirements.txt'))
    $speaks = if ($Voice) { $Voice } else { $saved.BRIDGE_VOICE }
    if ($speaks -and $speaks -ne 'off') { $lists += '-r', (Join-Path $PSScriptRoot 'requirements-voice.txt') }
    & $python -m pip install --quiet --disable-pip-version-check --require-hashes --only-binary :all: @lists
    if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'The extra packages did not install. Check the internet connection and run this again.' }
    # The skills he has already are updated too, so take every vector file there is.
    foreach ($file in Get-ChildItem -LiteralPath $Program -Filter 'vector_*.py') { Copy-Item -LiteralPath $file.FullName -Destination $Folder -Force }
    if ($Voice -and $Voice -ne 'off') {
        Write-Host '  fetching his voice, which can take a few minutes the first time'
        & $python (Join-Path $Folder 'vector_voice.py') install
        if ($LASTEXITCODE -ne 0) { Stop-WithMessage 'His voice did not download. Check the internet connection and run this again.' }
    }
    $pythonw = $private
}
Copy-Item -LiteralPath (Join-Path $Program 'vector_claude_bridge.py') -Destination $Bridge -Force
$config = @{ BRIDGE_KEY = New-Password }
if ($saved) {
    # Keep the password and any settings added by hand.
    foreach ($item in $saved.PSObject.Properties) { $config[$item.Name] = $item.Value }
}
$config['BRIDGE_CLAUDE'] = $claude
$config['BRIDGE_PORT'] = $Port
$config['BRIDGE_AUTH'] = $Auth
if ($Extras) { $config['BRIDGE_EXTRAS'] = $Extras }
if ($Learn) { $config['BRIDGE_LEARN'] = $Learn }
if ($Voice) { $config['BRIDGE_VOICE'] = $Voice }
if ($Body) { $config['BRIDGE_BODY'] = $Body }
if ($Sounds) { $config['BRIDGE_SOUNDS'] = $Sounds }
if ($Return) { $config['BRIDGE_RETURN'] = $Return }
if ($Bar) { $config['BRIDGE_BAR'] = $Bar }
if ($PSBoundParameters.ContainsKey('Town')) { $config['BRIDGE_TOWN'] = $Town.Trim() }
if ($PSBoundParameters.ContainsKey('Topics')) { $config['BRIDGE_TOPICS'] = $Topics.Trim() }
if ($Skills) { $config['BRIDGE_SKILLS'] = $(if ($list -eq 'off') { '' } else { $list }) }
if ($Sleep) {
    $config['BRIDGE_SLEEP'] = $Sleep
    Remove-Item -LiteralPath (Join-Path $Folder 'sleep.json') -Force -ErrorAction SilentlyContinue  # what he was told before
}
if ($Calendar) { $config['BRIDGE_CALENDAR'] = (Read-Host 'Paste the private calendar link, then press Enter').Trim() }
$config | ConvertTo-Json | Set-Content -LiteralPath "$ConfigFile.new" -Encoding UTF8  # so that being cut off leaves the old one
Move-Item -LiteralPath "$ConfigFile.new" -Destination $ConfigFile -Force
$StoppedBridge = $null  # from here on the new one is started

Write-Host '3 of 4: starting it, now and at every sign-in'
New-StartupShortcut $pythonw
Start-Bridge $pythonw
foreach ($try in 1..60) {  # the first start can take a while
    $probe = New-Object Net.Sockets.TcpClient
    try { $probe.Connect('127.0.0.1', $Port); break } catch { Start-Sleep -Milliseconds 500 } finally { $probe.Close() }
}

Write-Host '4 of 4: asking Claude a test question (up to a minute)'
$url = "http://127.0.0.1:$Port/v1"
$question = @{
    model    = 'haiku'
    messages = @(@{ role = 'user'; content = 'Say hello to your owner in one short sentence.' })
} | ConvertTo-Json -Depth 5
$timer = [Diagnostics.Stopwatch]::StartNew()
try {
    $answer = Invoke-RestMethod -Uri "$url/chat/completions" -Method Post -Body $question `
        -ContentType 'application/json' -TimeoutSec 90 `
        -Headers @{ Authorization = "Bearer $($config['BRIDGE_KEY'])" }
} catch {
    $detail = $_.Exception.Message
    if ($_.ErrorDetails) { $detail = $_.ErrorDetails.Message }
    Stop-WithMessage "The connector is installed, but the test failed: $detail`nIts log is $(Join-Path $Folder 'bridge.log')"
}
$seconds = [math]::Round($timer.Elapsed.TotalSeconds, 1)

Write-Host ''
Write-Host "It works. Claude said, in $seconds seconds: $($answer.choices[0].message.content)" -ForegroundColor Green
Write-Host ''
Write-Host "Extras: $(if ($config['BRIDGE_EXTRAS'] -eq 'on') { 'on' } else { 'off' })"
if ($config['BRIDGE_EXTRAS'] -eq 'on') {
    if ($config['BRIDGE_LEARN'] -eq 'off') { Write-Host 'Learning about you: off' }
    else { Write-Host "Learning about you: on, in $(Join-Path $Folder 'about_me.md')" }
}
Write-Host "Voice: $(if ($config['BRIDGE_VOICE']) { $config['BRIDGE_VOICE'] } else { 'off' })"
Write-Host "Body controls: $(if ($config['BRIDGE_BODY'] -eq 'on') { 'on' } else { 'off' })"
Write-Host "Drives back to his charger: $(if ($config['BRIDGE_RETURN'] -eq 'on' -and $config['BRIDGE_BODY'] -eq 'on') { 'on' } else { 'off' })"
Write-Host "Remarks when stroked or picked up: $(if ($config['BRIDGE_SOUNDS'] -eq 'on') { 'on' } else { 'off' })"
Write-Host "Skills: $(if ($config['BRIDGE_SKILLS']) { $config['BRIDGE_SKILLS'] } else { 'none' })"
Write-Host "Sleeping hours: $(if ($config['BRIDGE_SLEEP']) { $config['BRIDGE_SLEEP'] } else { 'off' })"
Write-Host 'In WirePod, open Server Settings > Knowledge Graph, choose Custom, and enter:'
Write-Host "  API Key:         $($config['BRIDGE_KEY'])"
Write-Host "  API Endpoint:    $url"
Write-Host '  LLM Model Name:  haiku'
