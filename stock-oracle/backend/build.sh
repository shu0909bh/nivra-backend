#!/usr/bin/env bash
set -o errexit

python -m pip install --upgrade pip setuptools wheel
python -m pip install --no-cache-dir --upgrade -r requirements-render.txt
python manage.py collectstatic --noinput --clear
python manage.py migrate --noinput
