"""`python -m bookbot.starter DIR [--demo] [--name NAME]`: the same as `bookbot init`."""

import sys

from bookbot.starter import main

if __name__ == "__main__":
    sys.exit(main())
