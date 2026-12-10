@echo off
rem Kai setup: setup.cmd [--dry-run] [--yes] [--dev] [--models big]
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0src\tools\setup.ps1" %*
