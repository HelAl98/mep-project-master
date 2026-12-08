"""Old Word/Excel files (.doc, .xls, .xlsb, .rtf) are saved once as .docx/.xlsx with the Office on this computer.

Word/Excel open a temporary copy, hidden, with macros disabled, so the original and any
Office window the user has open are not involved. Results stay in the project's state folder.
"""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

TARGET = {'.doc': '.docx', '.rtf': '.docx', '.xls': '.xlsx', '.xlsb': '.xlsx'}

_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$jobs = Get-Content -LiteralPath $env:MEP_CONVERT_JOBS -Raw -Encoding UTF8 | ConvertFrom-Json
function Start-Office([string]$program, [string]$process) {
  $before = @(Get-Process $process -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })
  $app = New-Object -ComObject $program
  Get-Process $process -ErrorAction SilentlyContinue | Where-Object { $before -notcontains $_.Id } | ForEach-Object { Add-Content -LiteralPath $env:MEP_CONVERT_PIDS -Value $_.Id }
  $app.Visible = $false
  $app.AutomationSecurity = 3
  $app
}
function Convert-Group($list, [string]$program, [string]$process, [scriptblock]$prepare, [scriptblock]$one) {
  if (-not $list) { return }
  $app = $null
  try {
    $app = Start-Office $program $process
    & $prepare $app
    foreach ($job in $list) {
      try { & $one $app $job }
      catch { [IO.File]::WriteAllText($job.error, $_.Exception.Message) }
    }
  } finally { if ($app) { try { $app.Quit() } catch {}; [void][Runtime.InteropServices.Marshal]::ReleaseComObject($app) } }
}
$word = @($jobs | Where-Object { $_.kind -eq '.docx' })
$excel = @($jobs | Where-Object { $_.kind -eq '.xlsx' })
Convert-Group $word 'Word.Application' 'WINWORD' { param($app) $app.DisplayAlerts = 0 } {
  param($app, $job)
  $doc = $app.Documents.Open($job.source, $false, $true, $false, 'no-password')
  try {
    if ($doc.Revisions.Count -gt 0) { $doc.AcceptAllRevisions() }
    $doc.SaveAs2($job.target, 12)
  } finally { $doc.Close(0) }
}
Convert-Group $excel 'Excel.Application' 'EXCEL' { param($app) $app.DisplayAlerts = $false; $app.EnableEvents = $false; $app.AskToUpdateLinks = $false } {
  param($app, $job)
  $book = $app.Workbooks.Open($job.source, 0, $true, 5, 'no-password')
  try { $book.SaveAs($job.target, 51) } finally { $book.Close($false) }
}
'''


def available(kind):
    if sys.platform != 'win32':
        return False
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, ('Word' if kind == '.docx' else 'Excel') + '.Application'))
        return True
    except OSError:
        return False


def location(cfg, file):
    """Where the readable copy of this exact file content is kept."""
    return Path(cfg['database']).resolve().parent / 'converted' / (file['sha256'] + TARGET[Path(file['relative_path']).suffix.lower()])


def convert(cfg, files, timeout=1800):
    """Convert what is not converted yet. A file Office cannot open leaves a .error note beside its place."""
    waiting = {}
    for file in files:
        target = location(cfg, file)
        if not target.exists() and not target.with_suffix('.error').exists() and available(target.suffix):
            waiting[target] = file
    if not waiting:
        return 0
    cache = next(iter(waiting)).parent
    cache.mkdir(parents=True, exist_ok=True)
    root = Path(cfg['source_directory'])
    with tempfile.TemporaryDirectory(prefix='mep-office-', ignore_cleanup_errors=True) as folder:
        folder = Path(folder).resolve()
        jobs = []
        for n, (target, file) in enumerate(waiting.items()):
            original = root / file['relative_path']
            source = folder / (str(n) + original.suffix.lower())
            shutil.copyfile(original, source)
            os.chmod(source, 0o600)
            jobs.append({'source': str(source), 'target': str(folder / (str(n) + '-new' + target.suffix)), 'error': str(folder / (str(n) + '.error')), 'kind': target.suffix})
        listing, pids = folder / 'jobs.json', folder / 'pids.txt'
        listing.write_text(json.dumps(jobs), encoding='utf-8')
        pids.write_text('', encoding='utf-8')
        command = ['powershell', '-NoProfile', '-NonInteractive', '-EncodedCommand', base64.b64encode(_SCRIPT.encode('utf-16-le')).decode()]
        failure = ''
        try:
            done = subprocess.run(command, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                                  env={**os.environ, 'MEP_CONVERT_JOBS': str(listing), 'MEP_CONVERT_PIDS': str(pids)})
            if done.returncode:
                failure = done.stderr.decode('utf-8', 'replace')[-300:]
        except subprocess.TimeoutExpired:
            failure = 'Office did not finish in time'
            for pid in pids.read_text(encoding='utf-8-sig', errors='ignore').split():
                subprocess.run(['taskkill', '/F', '/PID', pid], capture_output=True)
        count = 0
        for (target, _), job in zip(waiting.items(), jobs):
            made, error = Path(job['target']), Path(job['error'])
            if error.exists():
                target.with_suffix('.error').write_text(error.read_text(encoding='utf-8', errors='replace')[:300], encoding='utf-8')
            elif made.exists():
                temporary = target.with_suffix('.partial')
                shutil.copyfile(made, temporary)
                os.replace(temporary, target)
                count += 1
        if failure and not count:
            print('Old Office files were not converted: ' + failure, file=sys.stderr)
        return count
