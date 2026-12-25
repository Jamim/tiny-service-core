from typing import Any

from . import settings


def init_sentry() -> None:
    if not settings.sentry_dsn:
        return

    import logging

    import sentry_sdk
    from sentry_sdk.integrations.logging import LoggingIntegration

    logging.captureWarnings(True)

    options: dict[str, Any] = {}
    if settings.admin_origin:
        # requests to an admin API hold passwords, codes and session cookies,
        # and local variables hold the requests
        options = {
            'include_local_variables': False,
            'max_request_body_size': 'never',
        }

    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.app_env,
        traces_sample_rate=settings.traces_sample_rate,
        integrations=[LoggingIntegration(event_level=logging.WARNING)],
        **options,
    )
