"""Public catalog views."""

from django.http import JsonResponse


# --- Catalog (public) ---
def categories(request):
    return JsonResponse({"categories": []})


def services(request):
    return JsonResponse([], safe=False)


def service_detail(request, id):
    return JsonResponse({"id": id})
