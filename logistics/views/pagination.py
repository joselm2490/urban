from django.core.paginator import Paginator


def paginate_queryset(
    request,
    object_list,
    default_per_page=10,
    page_param='page',
    per_page_param='per_page',
):
    """Paginate any queryset or sequence using standardized per_page options."""
    allowed = (10, 25, 50, 100)
    raw_per_page = (request.GET.get(per_page_param) or '').strip()
    try:
        per_page = int(raw_per_page)
    except (TypeError, ValueError):
        per_page = default_per_page
    if per_page not in allowed:
        per_page = default_per_page

    paginator = Paginator(object_list, per_page)
    page_obj = paginator.get_page(request.GET.get(page_param, 1))
    return page_obj, per_page
