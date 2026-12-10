"""PCH-01a: the host command classifier decides how risky a PowerShell command is before it runs on the real PC."""
import pytest

from kai.host.classify import classify

ROOTS = [r"C:\Users\me", r"C:\Users\me\AppData\Local\Temp"]


def risk(cmd):
    v = classify(cmd, home=r"C:\Users\me", roots=ROOTS)
    return "DENY" if v.denied else v.risk.name


@pytest.mark.parametrize("cmd", [
    "Get-CimInstance Win32_PhysicalMemory | Measure-Object -Property Capacity -Sum",
    "Get-CimInstance Win32_VideoController | Select-Object Name, AdapterRAM",
    "nvidia-smi --query-gpu=name,memory.total --format=csv",
    "systeminfo",
    "ipconfig /all",
    "Get-ChildItem $env:TEMP -Recurse | Measure-Object -Property Length -Sum",
    "Get-Process | Sort-Object CPU -Descending | Select-Object -First 5",
    "Get-PSDrive -PSProvider FileSystem",
    "$m = Get-CimInstance Win32_ComputerSystem; $m.TotalPhysicalMemory / 1GB",
    "python --version",
    "dir C:\\Users\\me\\Desktop",
    "Write-Output 'Remove-Item is just text here'",
])
def test_read_only(cmd):
    assert risk(cmd) == "READ"


@pytest.mark.parametrize("cmd", [
    r"New-Item -ItemType Directory -Path C:\Users\me\Desktop\test",
    r"mkdir C:\Users\me\Desktop\projects",
    "New-Item -ItemType File notes.txt",
    r"Set-Content -Path $HOME\Desktop\hello.txt -Value 'hi'",
    r"'hello' > C:\Users\me\Desktop\a.txt",
    "ipconfig /flushdns",
    "Clear-DnsClientCache",
    r"Copy-Item C:\Users\me\a.txt C:\Users\me\Documents\a.txt",
    "Start-Process notepad",
])
def test_local_write(cmd):
    assert risk(cmd) == "WRITE_LOCAL"


@pytest.mark.parametrize("cmd", [
    r"Remove-Item C:\Users\me\Desktop\old -Recurse",
    "Clear-RecycleBin -Force",
    r"Get-ChildItem $env:TEMP | Remove-Item -Recurse -Force",
    "Stop-Process -Name chrome",
    "Restart-Service Spooler",
    r"New-Item -ItemType Directory -Path D:\data\x",                # outside the allowed folders
    r"Set-ItemProperty -Path HKCU:\Software\X -Name a -Value 1",
    "winget install vlc",
    "Invoke-Expression $code",
    "some-unknown-tool --do-things",
    "Start-Process powershell -Verb RunAs",
    "[System.IO.File]::Delete('C:\\Users\\me\\a.txt')",
])
def test_destructive(cmd):
    assert risk(cmd) == "DESTRUCTIVE"


@pytest.mark.parametrize("cmd", [
    "Format-Volume -DriveLetter D",
    "format D: /q",
    "Clear-Disk -Number 1 -RemoveData",
    "diskpart",
    r"Remove-Item C:\Windows\System32 -Recurse -Force",
    r"Remove-Item C:\ -Recurse",
    r"Remove-Item C:\Users\me -Recurse -Force",
    "Set-MpPreference -DisableRealtimeMonitoring $true",
    "netsh advfirewall set allprofiles state off",
    "vssadmin delete shadows /all",
])
def test_denied(cmd):
    assert risk(cmd) == "DENY"


def test_format_table_is_not_format_volume():
    assert risk("Get-Process | Format-Table Name, Id") == "READ"


def test_verdict_explains_itself():
    v = classify("Clear-RecycleBin -Force", home=r"C:\Users\me", roots=ROOTS)
    assert "clear-recyclebin" in " ".join(v.reasons).lower()
