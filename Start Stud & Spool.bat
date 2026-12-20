@echo off
title Stud ^& Spool
cd /d "%~dp0"
python server.py
if errorlevel 1 pause
