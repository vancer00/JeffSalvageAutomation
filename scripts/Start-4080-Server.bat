@echo off
title JeffAutomation 4080 Server
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0launch-4080-server.ps1"
