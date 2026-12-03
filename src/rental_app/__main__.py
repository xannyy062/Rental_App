import sys

import uvicorn
from pydantic import ValidationError

from rental_app.app import create_app
from rental_app.config import get_settings

FIELD_MESSAGES = {
    "database_url": "expected a PostgreSQL DSN",
    "port": "expected an integer from 1 to 65535",
    "log_level": "expected debug, info, warning or error",
    "environment": "expected development, test or production",
    "app_version": "expected a string",
}


def main() -> int:
    try:
        settings = get_settings()
    except ValidationError as error:
        for issue in error.errors(include_input=False, include_context=False, include_url=False):
            field = str(issue["loc"][0])
            if issue["type"] == "extra_forbidden":
                print("Invalid configuration in .env: unknown setting", file=sys.stderr)
            elif field in FIELD_MESSAGES:
                message = (
                    "required setting" if issue["type"] == "missing" else FIELD_MESSAGES[field]
                )
                print(f"Invalid configuration for {field.upper()}: {message}", file=sys.stderr)
            else:
                print("Invalid application configuration", file=sys.stderr)
        return 1

    uvicorn.run(
        create_app(settings),
        host="0.0.0.0",
        port=settings.port,
        log_level=settings.log_level,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
