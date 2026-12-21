import csv
from django.http import HttpResponse


def csv_response(filename: str, headers: list[str], rows) -> HttpResponse:
    """Return a UTF-8 BOM CSV download response compatible with Microsoft Excel."""
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response.write('\ufeff')
    writer = csv.writer(response)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return response
