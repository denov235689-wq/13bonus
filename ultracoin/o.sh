#!/bin/bash
# UltraCoin (asl versiya) o'rnatish: fayllarni ~/ultra ga yuklaydi
set -e
mkdir -p ~/ultra/assets && cd ~/ultra
R=https://raw.githubusercontent.com/denov235689-wq/13bonus/main/ultracoin
curl -fsSL $R/bot.py -o bot.py
curl -fsSL $R/index.html -o index.html
curl -fsSL $R/assets/welcome.jpg -o assets/welcome.jpg
echo "OK: asl UltraCoin fayllari yuklandi"
ls -la ~/ultra
