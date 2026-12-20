#!/bin/bash
# UltraCoin o'rnatish: fayllarni ~/ultra ga yuklaydi
set -e
mkdir -p ~/ultra && cd ~/ultra
R=https://raw.githubusercontent.com/denov235689-wq/13bonus/main/ultracoin
curl -fsSL $R/bot.py -o bot.py
curl -fsSL $R/index.html -o index.html
echo "OK: bot.py va index.html yuklandi"
ls -la ~/ultra
