import time


class RequestLoggingMiddleware:
    """
    Prints one line per request:  [API] POST /api/documents/ -> 201 (12.34 ms)

    Django builds this object once at startup (__init__) and then calls it
    for every request (__call__). Everything before get_response() runs on the
    way in; everything after runs on the way out, once the view has returned.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start = time.perf_counter()
        response = self.get_response(request)
        elapsed_ms = (time.perf_counter() - start) * 1000

        print(
            f"[API] {request.method} {request.get_full_path()} "
            f"-> {response.status_code} ({elapsed_ms:.2f} ms)",
            flush=True,
        )
        return response
