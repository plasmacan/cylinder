import logging
import sys
from pathlib import Path

import waitress

this_file_directory = Path(__file__).resolve().parent
sys.path.insert(0, str(this_file_directory.parent))
import src.cylinder as cylinder


def main():
    app = cylinder.get_app(app_map, log_level=logging.DEBUG)
    waitress.serve(app, host="127.0.0.42", port=80)


def app_map(request):
    return this_file_directory, "minimum_site"


if __name__ == "__main__":
    main()
