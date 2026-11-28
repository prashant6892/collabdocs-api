from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Resource already exists."
    default_code = "conflict"


def custom_exception_handler(exc, context):
    """
    Every error leaves the API in the same shape:
        {"error": "<human message>", "status_code": 400, "details": {...}}
    """
    # Convert model-level exceptions DRF does not know about.
    if isinstance(exc, ObjectDoesNotExist) and not isinstance(exc, Http404):
        exc = Http404(str(exc) or "Object not found.")
    elif isinstance(exc, IntegrityError):
        exc = Conflict(detail="This action conflicts with existing data.")
    elif isinstance(exc, DjangoValidationError):
        # e.g. ?workspace=not-a-uuid reaching a UUIDField lookup
        exc = ValidationError({"error": exc.messages})

    response = exception_handler(exc, context)
    if response is None:
        return None  # unhandled -> Django's 500

    data = response.data
    if isinstance(exc, Http404):
        raw = str(exc)
        # DRF's get_object_or_404 says "No Document matches the given query."
        if raw.startswith("No ") and "matches the given query" in raw:
            message = f"{raw[3:].split(' matches')[0]} not found."
        else:
            message = raw or "Not found."
        response.data = {"error": message, "status_code": response.status_code}
        return response

    if isinstance(data, dict) and set(data.keys()) == {"detail"}:
        message, details = str(data["detail"]), None
    else:
        message, details = "Validation failed.", data

    body = {"error": message, "status_code": response.status_code}
    if details is not None:
        body["details"] = details
    response.data = body
    return response


def error_response(message, http_status, **extra):
    """Helper for views that return an error directly."""
    return Response({"error": message, "status_code": http_status, **extra}, status=http_status)
