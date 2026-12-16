"""`python -m tools.optimizer_trial key|run`: nạp Django rồi chạy `scenario.main`."""

import os
import sys

import django

if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")
    django.setup()

    from tools.optimizer_trial.scenario import main

    main(sys.argv[1:])
