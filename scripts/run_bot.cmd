@echo off
rem Run the ONT bot in the foreground (Ctrl+C to stop). Logs also go to state\ont_bot.log.
cd /d "%~dp0.."
python -m ontbot run
