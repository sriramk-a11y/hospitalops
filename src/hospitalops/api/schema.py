"""Print the API's OpenAPI schema. `make types` turns it into types for the web screen."""

import json

from hospitalops.api.app import create_app
from hospitalops.config import Settings


def schema() -> str:
    return json.dumps(create_app(Settings(app_env="dev")).openapi(), indent=2) + "\n"


if __name__ == "__main__":
    print(schema(), end="")
