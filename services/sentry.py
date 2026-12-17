import logging

import sentry_sdk
import structlog
from environs import Env
from sentry_sdk.integrations.django import DjangoIntegration
from sentry_sdk.integrations.logging import LoggingIntegration, ignore_logger_for_events


env = Env()
logger = structlog.get_logger(__name__)


def initialise_sentry():
    """
    Initialise Sentry client
    We initialise the client here so as not to pollute global settings with
    poorly named values, ie "dsn".
    """
    dsn = env.str("SENTRY_DSN", default=None)
    environment = env.str("SENTRY_ENVIRONMENT", default="localhost")

    if dsn is None:
        return

    ignore_logger_for_events("django_structlog")
    ignore_logger_for_events("django_structlog.middlewares.request")

    sentry_sdk.init(
        dsn,
        environment=environment,
        integrations=[
            DjangoIntegration(cache_spans=False),
            LoggingIntegration(
                # Send ERROR and higher as events for triage,
                # keep INFO and higher as breadcrumbs for context,
                # and leave standalone Sentry Logs disabled.
                level=None,
                event_level=logging.ERROR,
                breadcrumb_level=logging.INFO,
            ),
        ],
        # Keep automatic stack traces off for plain log events
        attach_stacktrace=False,
        # Keep scrubbing local variables whose names match Sentry's denylist
        data_collection={"stack_frame_variables": {"mode": "denylist"}},
    )
