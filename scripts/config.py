"""Project-wide device defaults."""

import logging

DEFAULT_URL = "default"

logging.basicConfig(
    format="[%(asctime)s.%(msecs)03d][%(levelname)s][%(name)s] %(message)s",
    level=logging.INFO,
    datefmt="%Y-%m-%dT%H:%M:%S"
)
logging.getLogger("riden").setLevel(logging.DEBUG)
# logging.getLogger("tmodbus").setLevel(logging.DEBUG)