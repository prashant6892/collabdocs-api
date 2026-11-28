from django.conf import settings


class SimulatedFailure(Exception):
    """Raised on purpose inside an atomic block to demonstrate rollback."""


def maybe_simulate_failure(request):
    """
    If ?simulate_failure=true is on the URL (and allowed in settings), blow up
    AFTER all the writes in the atomic block have been issued. The database
    then rolls every one of them back - which is exactly what the demo shows.
    """
    flag = request.query_params.get("simulate_failure", "").lower() in ("1", "true", "yes")
    if flag and settings.ALLOW_SIMULATED_FAILURES:
        raise SimulatedFailure(
            "Simulated failure after all writes were issued. "
            "The whole transaction was rolled back and nothing was saved."
        )


def parse_csv(value):
    return [v.strip() for v in value.split(",") if v.strip()] if value else []


def parse_int(value, name):
    """Turn a query param into an int or return a clean 400 instead of a 500."""
    from rest_framework.exceptions import ValidationError

    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError({name: f"'{value}' is not a whole number."})
