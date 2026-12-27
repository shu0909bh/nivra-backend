from django.utils.cache import add_never_cache_headers, patch_vary_headers


class PrivateApiResponses:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path.startswith("/api/"):
            add_never_cache_headers(response)
            patch_vary_headers(response, ["Authorization"])
        return response
